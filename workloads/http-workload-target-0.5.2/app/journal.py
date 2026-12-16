"""Event journal on the app's data volume (http-workload-target 0.3.0).

Every accepted `POST /data` is appended as one JSON line to the current journal segment in
`<DATA_DIR>/journal/`. A single writer task batches the records and writes them from a worker
thread (the event loop never blocks on the disk):

  · durable records (events with `"store": true`, and every record while the journal is failing)
    are acknowledged only after `fdatasync` (group commit);
  · the rest are acknowledged once queued and synced every `sync_ms`.

The queue is bounded (`max_pending`): when the disk cannot keep up, `append()` waits for room, so
a slow disk shows up as request latency. Segments roll at `segment_bytes`; on every roll the oldest
segments are deleted while the journal is over `retention_bytes`. Synced pages are dropped from the
page cache (`posix_fadvise(DONTNEED)`) so that the journal does not inflate the container memory.

If a write fails (for example `ENOSPC`, no space left on the volume) the records of that batch are
lost, `broken` is set and durable callers get `JournalError`. The next successful batch clears it.

Optional TRACE file: `append(..., trace=bytes)` also appends `trace` to `trace_path` in the same
batch (not rotated, not part of the retention). 0.3.0 does not use it.
"""

import asyncio
import errno
import logging
import os
import time
from collections import deque
from datetime import datetime, timezone
from typing import Optional

log = logging.getLogger("uvicorn.error")

SEGMENT_PREFIX = "events-"
SEGMENT_SUFFIX = ".log"
ACTIVE_GRACE_S = 60        # retention never deletes a segment written in the last minute
LOG_EVERY_S = 30           # repeated write failures are logged at most this often


class JournalError(Exception):
    """A record could not be written (or synced) to the journal."""


def _fadvise_dontneed(fd: int) -> None:
    try:
        os.posix_fadvise(fd, 0, 0, os.POSIX_FADV_DONTNEED)
    except (AttributeError, OSError):
        pass


def volume_usage(path: str) -> dict:
    """Size, free bytes and use of the filesystem that holds `path`. Never raises."""
    try:
        st = os.statvfs(path)
        size = st.f_blocks * st.f_frsize
        free = st.f_bavail * st.f_frsize
        return {"size_bytes": size, "free_bytes": free,
                "used_pct": round(100 * (size - free) / size, 2) if size else None}
    except OSError as e:
        return {"error": f"{e.__class__.__name__}: {e}"}


def dir_usage(path: str) -> dict:
    """Files and bytes (allocated) under `path`, recursively. Never raises."""
    files = size = 0
    try:
        for root, _dirs, names in os.walk(path):
            for n in names:
                try:
                    st = os.lstat(os.path.join(root, n))
                except OSError:
                    continue
                files += 1
                size += getattr(st, "st_blocks", 0) * 512 or st.st_size
    except OSError:
        pass
    return {"files": files, "bytes": size}


def purge_dir(path: str) -> dict:
    """Deletes every file under `path` (keeps the directory). Never raises."""
    removed = freed = 0
    os.makedirs(path, exist_ok=True)
    for root, dirs, names in os.walk(path, topdown=False):
        for n in names:
            p = os.path.join(root, n)
            try:
                st = os.lstat(p)
                os.unlink(p)
                removed += 1
                freed += getattr(st, "st_blocks", 0) * 512 or st.st_size
            except OSError:
                pass
        for d in dirs:
            try:
                os.rmdir(os.path.join(root, d))
            except OSError:
                pass
    return {"files": removed, "bytes": freed}


class Journal:
    def __init__(self, directory: str, *, segment_bytes: int, retention_bytes: int,
                 sync_ms: float, max_pending: int, owner: str = "",
                 trace_path: Optional[str] = None, batch_max: int = 512):
        self.dir = directory
        self.segment_bytes = int(segment_bytes)
        self.retention_bytes = int(retention_bytes)
        self.sync_s = max(0.001, float(sync_ms) / 1000.0)
        self.max_pending = int(max_pending)
        self.owner = owner
        self.trace_path = trace_path
        self.batch_max = int(batch_max)
        self._q: Optional[asyncio.Queue] = None
        self._task: Optional[asyncio.Task] = None
        self._fd: Optional[int] = None
        self._seg_name: Optional[str] = None
        self._seg_size = 0
        self._synced_size = 0
        self._dirty = False
        self._trace_fd: Optional[int] = None
        self._trace_dirty = False
        self._last_sync = time.monotonic()
        self._seq = 0
        self.error: Optional[str] = None
        self.error_since: Optional[float] = None
        self._last_error_log = 0.0
        self._failed_since_log = 0
        self.counters = {"written_records": 0, "failed_records": 0, "batches": 0, "syncs": 0,
                         "segments_opened": 0, "segments_deleted": 0, "trace_bytes": 0}
        self._lat_ms = deque(maxlen=512)

    # ------------------------------------------------------------------ public

    @property
    def broken(self) -> bool:
        return self.error is not None

    async def start(self) -> None:
        """Opens the first segment (a failure here only marks the journal as broken) and starts
        the writer task. Must run inside the event loop."""
        self._q = asyncio.Queue(maxsize=self.max_pending)
        try:
            await asyncio.to_thread(self._open_segment)
            await asyncio.to_thread(self._apply_retention)
        except OSError as e:
            self._failed(e, 0)
        self._task = asyncio.create_task(self._run(), name="journal-writer")

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):
                pass
        try:
            await asyncio.to_thread(self._sync_all)
        except OSError:
            pass

    async def append(self, record: bytes, durable: bool, trace: Optional[bytes] = None) -> None:
        """Queues `record` (waits for room if the queue is full). If `durable`, returns only once
        the record is on disk, or raises `JournalError`."""
        fut = asyncio.get_running_loop().create_future() if durable else None
        await self._q.put((record, fut, trace))
        if fut is not None:
            await fut

    def stats(self) -> dict:
        lat = sorted(self._lat_ms)

        def pct(p):
            return round(lat[min(len(lat) - 1, int(p * len(lat)))], 1) if lat else None
        return {"dir": self.dir, "current_segment": self._seg_name,
                "current_segment_bytes": self._seg_size, "segments": len(self._segments()),
                "segments_bytes": sum(s for _, s in self._segments_sizes()),
                "pending": self._q.qsize() if self._q is not None else 0,
                "max_pending": self.max_pending, "broken": self.broken, "error": self.error,
                "error_for_s": (round(time.monotonic() - self.error_since, 1)
                                if self.error_since is not None else None),
                "batch_ms_p50": pct(0.5), "batch_ms_p95": pct(0.95),
                "batch_ms_max": round(lat[-1], 1) if lat else None,
                "trace_path": self.trace_path, **self.counters}

    # ------------------------------------------------------------------ writer task

    async def _run(self) -> None:
        while True:
            batch = []
            try:
                batch.append(await asyncio.wait_for(self._q.get(), timeout=self.sync_s))
                while len(batch) < self.batch_max:
                    batch.append(self._q.get_nowait())
            except (asyncio.TimeoutError, asyncio.QueueEmpty):
                pass
            durable = any(fut is not None for _, fut, _ in batch)
            stale = time.monotonic() - self._last_sync >= self.sync_s
            sync = durable or ((self._dirty or self._trace_dirty or bool(batch)) and stale)
            if not batch and not sync:
                continue
            data = b"".join(rec for rec, _, _ in batch)
            trace = b"".join(t for _, _, t in batch if t)
            t0 = time.monotonic()
            try:
                await asyncio.to_thread(self._write, data, trace, sync)
                err = None
            except OSError as e:
                err = e
            self._lat_ms.append((time.monotonic() - t0) * 1000)
            self.counters["batches"] += 1
            if err is None:
                self.counters["written_records"] += len(batch)
                self.counters["trace_bytes"] += len(trace)
                if self.error is not None:
                    log.info("journal recovered after %.0fs (%d records failed meanwhile)",
                             time.monotonic() - self.error_since, self._failed_since_log)
                    self.error = self.error_since = None
                    self._failed_since_log = 0
            else:
                self._failed(err, len(batch))
            for _, fut, _ in batch:
                if fut is not None and not fut.done():
                    if err is None:
                        fut.set_result(None)
                    else:
                        fut.set_exception(JournalError(str(err)))

    def _failed(self, err: OSError, n: int) -> None:
        now = time.monotonic()
        self.counters["failed_records"] += n
        self._failed_since_log += n
        first = self.error is None
        self.error = f"[Errno {err.errno}] {err.strerror or err}" if err.errno else str(err)
        if first:
            self.error_since = now
        if first or now - self._last_error_log >= LOG_EVERY_S:
            log.error("journal write failed in %s: %s (%d records lost so far)", self.dir,
                      self.error, self._failed_since_log)
            self._last_error_log = now

    # ------------------------------------------------------------------ disk (worker thread)

    def _segments(self) -> list:
        try:
            return sorted(n for n in os.listdir(self.dir)
                          if n.startswith(SEGMENT_PREFIX) and n.endswith(SEGMENT_SUFFIX))
        except OSError:
            return []

    def _segments_sizes(self) -> list:
        out = []
        for n in self._segments():
            try:
                out.append((n, os.stat(os.path.join(self.dir, n)).st_size))
            except OSError:
                pass
        return out

    def _open_segment(self) -> None:
        os.makedirs(self.dir, exist_ok=True)
        self._seq += 1
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
        tag = f"-{self.owner}" if self.owner else ""
        name = f"{SEGMENT_PREFIX}{stamp}{tag}-{self._seq:04d}{SEGMENT_SUFFIX}"
        fd = os.open(os.path.join(self.dir, name), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o644)
        self._close_segment()
        self._fd, self._seg_name = fd, name
        self._seg_size = self._synced_size = 0
        self._dirty = False
        self.counters["segments_opened"] += 1

    def _close_segment(self) -> None:
        if self._fd is not None:
            try:
                if self._dirty:
                    os.fdatasync(self._fd)
                _fadvise_dontneed(self._fd)
            except OSError:
                pass
            try:
                os.close(self._fd)
            except OSError:
                pass
        self._fd = None

    def _apply_retention(self) -> None:
        sizes = self._segments_sizes()
        total = sum(s for _, s in sizes)
        now = time.time()
        for name, size in sizes:
            if total <= self.retention_bytes:
                break
            if name == self._seg_name:
                continue
            p = os.path.join(self.dir, name)
            try:
                if now - os.stat(p).st_mtime < ACTIVE_GRACE_S:
                    continue          # another pod may still be writing it (rolling update)
                os.unlink(p)
                total -= size
                self.counters["segments_deleted"] += 1
            except OSError:
                pass

    @staticmethod
    def _write_all(fd: int, data: bytes) -> None:
        view = memoryview(data)
        while view:
            n = os.write(fd, view)
            if n <= 0:
                raise OSError(errno.EIO, "short write")
            view = view[n:]

    def _write(self, data: bytes, trace: bytes, sync: bool) -> None:
        if self._fd is None:
            self._open_segment()
        elif self._seg_size >= self.segment_bytes:
            self._open_segment()
            self._apply_retention()
        if data:
            try:
                self._write_all(self._fd, data)
            except OSError:
                try:
                    os.ftruncate(self._fd, self._seg_size)    # drop the partial batch
                except OSError:
                    pass
                raise
            self._seg_size += len(data)
            self._dirty = True
        if trace and self.trace_path:
            if self._trace_fd is None:
                os.makedirs(os.path.dirname(self.trace_path), exist_ok=True)
                self._trace_fd = os.open(self.trace_path,
                                         os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o644)
            self._write_all(self._trace_fd, trace)
            self._trace_dirty = True
        if sync:
            self._sync_all()

    def _sync_all(self) -> None:
        if self._fd is not None and self._dirty:
            try:
                os.fdatasync(self._fd)
            except OSError:
                try:
                    os.ftruncate(self._fd, self._synced_size)
                except OSError:
                    pass
                self._seg_size = self._synced_size
                self._dirty = False
                raise
            _fadvise_dontneed(self._fd)
            self._synced_size = self._seg_size
            self._dirty = False
        if self._trace_fd is not None and self._trace_dirty:
            os.fdatasync(self._trace_fd)
            _fadvise_dontneed(self._trace_fd)
            self._trace_dirty = False
        self._last_sync = time.monotonic()
        self.counters["syncs"] += 1
