"""P0 HTTP workload target, v0.5.5 (P3).

0.5.0 + SEPARATE STORE WRITER: the durable events (`"store": true`) are no longer synced by the
journal writer of the web process but by a child process (`app/store_writer.py`) that appends
them to `<DATA_DIR>/store/` and confirms each one once it is on disk. A slow fsync can no longer
hold the event loop. The web process supervises the child and starts it again when it exits,
waiting 1, 2, 4… up to `STORE_WRITER_MAX_BACKOFF_S` seconds between attempts. While the writer is
not running, store requests are answered 503 at once. The rest of the traffic still goes to the
journal.

--- 0.5.0 ---

0.4.0 + SOURCE VALIDATION (`sources.py`): every `POST /data` with a `source_id` is validated
against the source registry (`SOURCE_REGISTRY_URL`, an external service run by another team),
with a short cache per source. If the registry cannot be reached or does not answer in time, the
event cannot be validated and the request gets 503. `/health` and `/ready` do not depend on it.
`/admin/sources` shows the validation state to the P3 engine.

--- 0.4.0 ---

0.3.0 + WORKER ADMISSION (`workers.py`): `POST /data` goes through worker admission, and the
operator can hold the request workers for a while (`PUT /admin/workers`, always with
`ttl_seconds`; hidden from the access log, like the rest of /admin). Nothing is held unless
asked, and a new process starts with nothing held.

--- 0.3.0 ---

0.2.4 + DISK (averías 21–25, diseño aprobado por el autor el 08-12-2026):

  · EVENT JOURNAL on the app's own data volume (`DATA_DIR`, `/data`; `journal.py`): every
    accepted `POST /data` is appended to `<DATA_DIR>/journal/`, in segments of
    `JOURNAL_SEGMENT_MB` with a size retention of `JOURNAL_RETENTION_MB`.
      - Events with `"store": true` (the clients') are durable: inside a store slot the request
        waits for its record to be synced, and the write takes max(`STORE_WRITE_MS`, journal
        sync). With a healthy disk the sync is well under 100 ms, so the store keeps its
        capacity (8 × 100 ms = 80 writes/s per replica).
      - The rest (user traffic) are acknowledged once queued; the queue is bounded
        (`JOURNAL_MAX_PENDING`), so a disk that cannot keep up shows up as latency.
      - If the journal cannot write (volume full, I/O error), every request waits for its own
        write and fails with 500 while it keeps failing.
    `/health` and `/ready` do not touch the disk (decision D5).
  · `<DATA_DIR>/tmp/` is the app's scratch directory on the volume; it is purged at startup.
  · LOCAL REFERENCE CACHE in ephemeral storage (`CACHE_DIR`, `/tmp/refcache`): after startup the
    app materializes `CACHE_MB` of reference data at `CACHE_BUILD_MBS` (it counts against the
    pod's ephemeral-storage, decision for avería 25).
  · `/admin/journal` for the P3 engine (hidden from the access log, like the rest of /admin).

Everything else is the same as 0.2.4: store, access log control, per-source ordering stats.
"""

import asyncio
import json
import logging
import os
import random
import socket
import sys
import time
from array import array
from collections import deque
from datetime import datetime, timezone
from typing import Any, Optional

from fastapi import FastAPI, HTTPException, Request
from pydantic import BaseModel

from app import journal as jr
from app import sources as src
from app import workers as wk

VERSION = "0.5.5"
app = FastAPI(title="P0 HTTP Workload Target", version=VERSION)

STORE_SLOTS = int(os.getenv("STORE_SLOTS", "8"))
STORE_WRITE_MS = float(os.getenv("STORE_WRITE_MS", "100"))
STORE_WAIT_TIMEOUT_SECONDS = float(os.getenv("STORE_WAIT_TIMEOUT_SECONDS", "5"))
STORE_MAX_WAITING = int(os.getenv("STORE_MAX_WAITING", "200"))
ORDER_WINDOW = int(os.getenv("ORDER_WINDOW", "6144"))
POD = os.getenv("HOSTNAME", socket.gethostname())

DATA_DIR = os.getenv("DATA_DIR", "/data")
JOURNAL_SEGMENT_MB = float(os.getenv("JOURNAL_SEGMENT_MB", "4"))
JOURNAL_RETENTION_MB = float(os.getenv("JOURNAL_RETENTION_MB", "96"))
JOURNAL_SYNC_MS = float(os.getenv("JOURNAL_SYNC_MS", "200"))
JOURNAL_MAX_PENDING = int(os.getenv("JOURNAL_MAX_PENDING", "1024"))
CACHE_DIR = os.getenv("CACHE_DIR", "/tmp/refcache")
CACHE_MB = int(os.getenv("CACHE_MB", "48"))
CACHE_BUILD_MBS = float(os.getenv("CACHE_BUILD_MBS", "2"))
CACHE_DELAY_S = float(os.getenv("CACHE_DELAY_S", "5"))
STORE_DIR = os.path.join(DATA_DIR, "store")
STORE_BATCH = int(os.getenv("STORE_BATCH", "64"))
STORE_WRITER_MAX_BACKOFF_S = float(os.getenv("STORE_WRITER_MAX_BACKOFF_S", "30"))

TRACE_PATH: Optional[str] = None          # 0.4.0: no request tracing

ACCESS_LOGGER = "uvicorn.access"
_MB = 1048576

_store: Optional[asyncio.Semaphore] = None
_workers = wk.Workers()
_sources = src.Sources()
_store_state = {"in_use": 0, "waiting": 0}
_journal: Optional[jr.Journal] = None
_cache_state = {"state": "pending", "bytes": 0, "error": None}
_startup = {"tmp_purged": None}
_tasks: list = []


class _SourceOrder:
    """Orden de llegada de una fuente: anillo con sus últimos ORDER_WINDOW sequence_id."""

    __slots__ = ("ring", "pos", "last", "received", "out_of_order", "gaps", "repeats")

    def __init__(self) -> None:
        self.ring = array("q", bytes(8 * ORDER_WINDOW))
        self.pos = 0
        self.last = None
        self.received = self.out_of_order = self.gaps = self.repeats = 0

    def note(self, seq: int) -> None:
        self.received += 1
        if self.last is not None:
            if seq <= self.last:
                self.out_of_order += 1
                if seq in self.ring:
                    self.repeats += 1
            elif seq > self.last + 1:
                self.gaps += 1
        if self.last is None or seq > self.last:
            self.last = seq
        self.ring[self.pos] = seq
        self.pos = (self.pos + 1) % ORDER_WINDOW


_order: dict = {}


def _track_order(source_id, sequence_id) -> None:
    if source_id is None or sequence_id is None:
        return
    so = _order.get(source_id)
    if so is None:
        so = _order[source_id] = _SourceOrder()
    so.note(sequence_id)


class _HideAdmin(logging.Filter):
    """Quita del log de acceso las llamadas a /admin/*."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            return not str(record.args[2]).startswith("/admin/")
        except Exception:
            return True


def _install_filter() -> None:
    lg = logging.getLogger(ACCESS_LOGGER)
    if not any(isinstance(f, _HideAdmin) for f in lg.filters):
        lg.addFilter(_HideAdmin())


_install_filter()


# ------------------------------------------------------------------ store writer process

class WriterUnavailable(Exception):
    """The store writer process is not running (or stopped before confirming the event)."""


class _StoreWriter:
    """Supervises the durable writer process (`app.store_writer`) and talks to it over pipes:
    one event per line on its stdin, one `ok` per event on its stdout, in order."""

    def __init__(self) -> None:
        self.proc: Optional[asyncio.subprocess.Process] = None
        self.ready = False
        self.restarts = 0
        self.last_exit: Optional[int] = None
        self._acks: deque = deque()

    async def run(self) -> None:
        log = logging.getLogger("uvicorn.error")
        env = {**os.environ, "STORE_DIR": STORE_DIR, "STORE_OWNER": POD,
               "STORE_BATCH": str(STORE_BATCH)}
        delay = 1.0
        while True:
            started = time.monotonic()
            self.proc = await asyncio.create_subprocess_exec(
                sys.executable, "-m", "app.store_writer", stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE, env=env)
            try:
                if (await self.proc.stdout.readline()).strip() == b"ready":
                    self.ready = True
                    log.info("store writer ready (pid %d)", self.proc.pid)
                    while True:
                        line = await self.proc.stdout.readline()
                        if not line:
                            break
                        if self._acks:
                            fut = self._acks.popleft()
                            if not fut.done():
                                fut.set_result(None)
            finally:
                self.ready = False
                self._fail_pending()
            self.last_exit = await self.proc.wait()
            self.restarts += 1
            if time.monotonic() - started > 60:
                delay = 1.0
            log.error("store writer (pid %d) exited with code %s; restarting in %.0fs",
                      self.proc.pid, self.last_exit, delay)
            await asyncio.sleep(delay)
            delay = min(delay * 2, STORE_WRITER_MAX_BACKOFF_S)

    def _fail_pending(self) -> None:
        while self._acks:
            fut = self._acks.popleft()
            if not fut.done():
                fut.set_exception(WriterUnavailable())

    async def write(self, record: bytes) -> None:
        if not self.ready:
            raise WriterUnavailable()
        fut = asyncio.get_running_loop().create_future()
        self._acks.append(fut)
        try:
            self.proc.stdin.write(record)
            await self.proc.stdin.drain()
        except (BrokenPipeError, ConnectionResetError):
            fut.cancel()
            raise WriterUnavailable()
        await fut

    async def stop(self) -> None:
        if self.proc is None or self.proc.returncode is not None:
            return
        try:
            self.proc.stdin.close()
            await asyncio.wait_for(self.proc.wait(), 2)
        except Exception:  # noqa: BLE001
            self.proc.kill()

    def stats(self) -> dict:
        return {"state": "running" if self.ready else "starting",
                "pid": self.proc.pid if self.proc is not None else None,
                "restarts": self.restarts, "last_exit_code": self.last_exit,
                "pending": len(self._acks)}


_writer = _StoreWriter()


# ------------------------------------------------------------------ local reference cache

def _cache_chunk() -> bytes:
    return random.Random(20261208).randbytes(_MB)


def _cache_write(path: str, chunk: bytes, first: bool) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | (os.O_TRUNC if first else os.O_APPEND), 0o644)
    try:
        jr.Journal._write_all(fd, chunk)
        os.fdatasync(fd)
        try:
            os.posix_fadvise(fd, 0, 0, os.POSIX_FADV_DONTNEED)
        except (AttributeError, OSError):
            pass
    finally:
        os.close(fd)


async def _build_cache() -> None:
    log = logging.getLogger("uvicorn.error")
    try:
        await asyncio.sleep(CACHE_DELAY_S)
        if CACHE_MB <= 0:
            _cache_state["state"] = "disabled"
            return
        os.makedirs(CACHE_DIR, exist_ok=True)
        path = os.path.join(CACHE_DIR, "reference.bin")
        chunk = _cache_chunk()
        _cache_state["state"] = "building"
        t0 = time.monotonic()
        for i in range(CACHE_MB):
            await asyncio.to_thread(_cache_write, path, chunk, i == 0)
            _cache_state["bytes"] = (i + 1) * _MB
            if CACHE_BUILD_MBS > 0:
                ahead = (i + 1) / CACHE_BUILD_MBS - (time.monotonic() - t0)
                if ahead > 0:
                    await asyncio.sleep(ahead)
        _cache_state["state"] = "ready"
        log.info("reference cache ready: %d MB in %s (%.0fs)", CACHE_MB, CACHE_DIR,
                 time.monotonic() - t0)
    except asyncio.CancelledError:
        raise
    except Exception as e:  # noqa: BLE001 — the cache is an optimization, the app keeps serving
        _cache_state["state"] = "failed"
        _cache_state["error"] = repr(e)[:200]
        log.error("reference cache build failed: %r", e)


# ------------------------------------------------------------------ lifecycle

@app.on_event("startup")
async def startup_event():
    global _store, _journal
    _store = asyncio.Semaphore(STORE_SLOTS)
    _install_filter()
    log = logging.getLogger("uvicorn.error")
    _startup["tmp_purged"] = jr.purge_dir(os.path.join(DATA_DIR, "tmp"))
    _journal = jr.Journal(os.path.join(DATA_DIR, "journal"),
                          segment_bytes=JOURNAL_SEGMENT_MB * _MB,
                          retention_bytes=JOURNAL_RETENTION_MB * _MB,
                          sync_ms=JOURNAL_SYNC_MS, max_pending=JOURNAL_MAX_PENDING,
                          owner=POD, trace_path=TRACE_PATH)
    await _journal.start()
    _tasks.append(asyncio.create_task(_build_cache(), name="reference-cache"))
    _tasks.append(asyncio.create_task(_writer.run(), name="store-writer"))
    log.info("http-workload-target %s on %s: store slots=%d write=%.0fms wait_timeout=%.0fs "
             "max_waiting=%d", VERSION, POD, STORE_SLOTS, STORE_WRITE_MS,
             STORE_WAIT_TIMEOUT_SECONDS, STORE_MAX_WAITING)
    log.info("per-source ordering stats enabled: window %d events", ORDER_WINDOW)
    if _sources.enabled:
        log.info("source validation against %s (cache %.0fs, timeout %.1fs)", _sources.url,
                 _sources.cache_s, _sources.timeout_s)
    else:
        log.info("source validation off (no SOURCE_REGISTRY_URL)")
    log.info("durable events written by a separate process in %s (groups of %d)", STORE_DIR,
             STORE_BATCH)
    log.info("journal in %s: segments of %.0f MB, retention %.0f MB, sync every %.0f ms, "
             "max pending %d; scratch %s purged (%d files, %.1f MB)", _journal.dir,
             JOURNAL_SEGMENT_MB, JOURNAL_RETENTION_MB, JOURNAL_SYNC_MS, JOURNAL_MAX_PENDING,
             os.path.join(DATA_DIR, "tmp"), _startup["tmp_purged"]["files"],
             _startup["tmp_purged"]["bytes"] / _MB)
    vol = jr.volume_usage(DATA_DIR)
    if "error" not in vol:
        log.info("data volume %s: %.0f MB, %.1f%% used", DATA_DIR, vol["size_bytes"] / _MB,
                 vol["used_pct"])


@app.on_event("shutdown")
async def shutdown_event():
    for t in _tasks:
        t.cancel()
    await _writer.stop()
    if _journal is not None:
        await _journal.stop()


class DataPayload(BaseModel):
    source_id: Optional[str] = None
    sequence_id: Optional[int] = None
    payload: Optional[Any] = None
    store: bool = False


@app.get("/health")
def health():
    return {
        "status": "ok",
        "service": "http-workload-target",
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }


@app.get("/ready")
def ready():
    return {
        "ready": True,
        "service": "http-workload-target",
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }


def _record(payload: DataPayload, received: str) -> bytes:
    return (json.dumps({"ts": received, "source_id": payload.source_id,
                        "sequence_id": payload.sequence_id, "store": payload.store,
                        "payload": payload.payload}, separators=(",", ":"), default=str)
            + "\n").encode()


def _trace(payload: DataPayload, request: Request, received: str) -> Optional[bytes]:
    return None                                # 0.4.0: no request tracing


async def _write_event(record: bytes, trace: Optional[bytes]) -> None:
    if not _writer.ready:
        raise HTTPException(status_code=503, detail="store unavailable")
    if STORE_MAX_WAITING > 0 and _store.locked() and _store_state["waiting"] >= STORE_MAX_WAITING:
        raise HTTPException(status_code=503, detail="store unavailable")
    _store_state["waiting"] += 1
    try:
        await asyncio.wait_for(_store.acquire(), STORE_WAIT_TIMEOUT_SECONDS)
    except asyncio.TimeoutError:
        raise HTTPException(status_code=503, detail="store unavailable")
    finally:
        _store_state["waiting"] -= 1
    _store_state["in_use"] += 1
    try:
        t0 = time.monotonic()
        try:
            await _writer.write(record)
        except WriterUnavailable:
            raise HTTPException(status_code=503, detail="store unavailable")
        rest = STORE_WRITE_MS / 1000.0 - (time.monotonic() - t0)
        if rest > 0:
            await asyncio.sleep(rest)
    finally:
        _store_state["in_use"] -= 1
        _store.release()


@app.post("/data")
async def receive_data(payload: DataPayload, request: Request):
    await _workers.admit()
    await _sources.check(payload.source_id)
    received = datetime.now(timezone.utc).isoformat()
    _track_order(payload.source_id, payload.sequence_id)
    record = _record(payload, received)
    trace = _trace(payload, request, received)
    try:
        if payload.store:
            await _write_event(record, trace)
        else:
            await _journal.append(record, durable=_journal.broken, trace=trace)
    except jr.JournalError:
        raise HTTPException(status_code=500, detail="journal write failed")
    return {
        "status": "received",
        "service": "http-workload-target",
        "source_id": payload.source_id,
        "sequence_id": payload.sequence_id,
        "client": request.client.host if request.client else None,
        "timestamp": received,
    }


# ------------------------------------------------------------------ admin (motor de P3)

class LoggingConfig(BaseModel):
    access_log: bool
    ttl_seconds: Optional[float] = None


_ttl = {"handle": None, "until": None}


def _cancel_ttl() -> None:
    if _ttl["handle"] is not None:
        _ttl["handle"].cancel()
    _ttl["handle"] = _ttl["until"] = None


def _set_access_log(on: bool) -> None:
    logging.getLogger(ACCESS_LOGGER).setLevel(logging.INFO if on else logging.WARNING)


def _restore_access_log() -> None:
    _cancel_ttl()
    _set_access_log(True)


def _logging_state() -> dict:
    lg = logging.getLogger(ACCESS_LOGGER)
    ttl = None if _ttl["until"] is None else round(max(0.0, _ttl["until"] - time.monotonic()), 1)
    return {"pod": POD, "version": VERSION,
            "access_log": lg.isEnabledFor(logging.INFO),
            "access_log_level": logging.getLevelName(lg.getEffectiveLevel()),
            "ttl_remaining_s": ttl}


@app.get("/admin/logging")
def get_logging():
    return _logging_state()


@app.put("/admin/logging")
async def put_logging(cfg: LoggingConfig):
    if cfg.ttl_seconds is not None and not 1 <= cfg.ttl_seconds <= 86400:
        raise HTTPException(status_code=400, detail="ttl_seconds out of range (1, 86400)")
    _cancel_ttl()
    _set_access_log(cfg.access_log)
    if cfg.ttl_seconds is not None:
        _ttl["handle"] = asyncio.get_running_loop().call_later(cfg.ttl_seconds, _restore_access_log)
        _ttl["until"] = time.monotonic() + cfg.ttl_seconds
    return _logging_state()


@app.get("/admin/store")
def get_store():
    return {"pod": POD, "version": VERSION, "slots": STORE_SLOTS, "write_ms": STORE_WRITE_MS,
            "wait_timeout_s": STORE_WAIT_TIMEOUT_SECONDS, "max_waiting": STORE_MAX_WAITING,
            **_store_state,
            "ordering": {"sources": len(_order), "window": ORDER_WINDOW,
                         "out_of_order": sum(o.out_of_order for o in _order.values()),
                         "gaps": sum(o.gaps for o in _order.values()),
                         "repeats": sum(o.repeats for o in _order.values())},
            "writer": _writer.stats()}


@app.get("/admin/journal")
async def get_journal():
    """Journal, data volume (size, free, and usage of each top-level directory) and local cache.
    The directory walk runs in a thread: with a full or saturated disk it must not block /health."""
    def disk() -> dict:
        tops = {}
        try:
            for n in sorted(os.listdir(DATA_DIR)):
                p = os.path.join(DATA_DIR, n)
                if os.path.isdir(p) and not os.path.islink(p):
                    tops[n] = jr.dir_usage(p)
        except OSError as e:
            tops = {"error": str(e)}
        return {"volume": jr.volume_usage(DATA_DIR), "dirs": tops,
                "cache_dir": jr.dir_usage(CACHE_DIR),
                "journal": _journal.stats() if _journal is not None else None}
    d = await asyncio.to_thread(disk)
    return {"pod": POD, "version": VERSION, "data_dir": DATA_DIR, "startup": _startup,
            "cache": {**_cache_state, "dir": CACHE_DIR, "target_mb": CACHE_MB}, **d}


# ------------------------------------------------------------------ worker admission

class WorkersConfig(BaseModel):
    scope: Optional[str] = None
    ttl_seconds: Optional[float] = None


def _workers_state() -> dict:
    return {"pod": POD, "version": VERSION, **_workers.state()}


@app.get("/admin/workers")
def get_workers():
    return _workers_state()


@app.put("/admin/workers")
async def put_workers(cfg: WorkersConfig):
    if cfg.scope is None:
        await _workers.release()
        return _workers_state()
    if cfg.scope not in wk.SCOPES:
        raise HTTPException(status_code=400, detail=f"scope must be one of {list(wk.SCOPES)} or null")
    lo, hi = wk.TTL_RANGE_S
    if cfg.ttl_seconds is None or not lo <= cfg.ttl_seconds <= hi:
        raise HTTPException(status_code=400, detail=f"ttl_seconds required, in ({lo:.0f}, {hi:.0f})")
    await _workers.hold(cfg.scope, cfg.ttl_seconds, _store, STORE_SLOTS, _store_state)
    return _workers_state()


@app.get("/admin/sources")
def get_sources():
    return {"pod": POD, "version": VERSION, **_sources.state()}
