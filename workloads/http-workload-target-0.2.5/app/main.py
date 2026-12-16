"""P0 HTTP workload target, v0.2.5 (P3).

Por defecto se comporta igual que la 0.1.0 (mismos endpoints y mismas respuestas). Añade:

  · ALMACÉN DE EVENTOS: si el cuerpo de `POST /data` lleva `"store": true`, el evento se escribe
    en un almacén con un número fijo de conexiones (`STORE_SLOTS`) y un tiempo de escritura fijo
    (`STORE_WRITE_MS`). Es la capacidad real de una réplica para eventos persistentes
    (8 × 100 ms = 80 escrituras/s por defecto). Esperar una conexión no gasta CPU: si la
    demanda pasa de esa capacidad, la latencia sube con la CPU baja y /health intacto.
    Si no se consigue conexión en `STORE_WAIT_TIMEOUT_SECONDS`, o ya hay `STORE_MAX_WAITING`
    peticiones esperando (cola acotada: el límite de memoria del target es 80Mi y cada petición
    en espera ocupa decenas de KB, medido el 06-12-2026), responde 503.
    Las peticiones sin `store` (las del generador de demanda de P3) no pasan por el almacén.
  · NIVEL DEL LOG DE ACCESO en caliente (`/admin/logging`). Con `ttl_seconds` vuelve solo a INFO
    pasado ese tiempo (0.2.1): la retirada no depende de que el motor siga vivo.
  · ORDEN DE LLEGADA POR FUENTE (0.2.3): para cada `source_id` guarda los últimos `ORDER_WINDOW`
    `sequence_id` en un anillo de tamaño fijo y cuenta los eventos fuera de orden, los huecos y
    los repetidos dentro de la ventana. La respuesta no cambia.
  · CONFIGURACIÓN EFECTIVA EN EL LOG DE ARRANQUE (0.2.4): versión, pod y parámetros del almacén.
  · RESPUESTAS IDEMPOTENTES (0.2.5): guarda la respuesta de cada (`source_id`, `sequence_id`)
    durante `IDEMPOTENCY_TTL_SECONDS`; si un client reintenta un evento ya recibido, devuelve la
    misma respuesta. Una tarea de fondo purga las entradas caducadas cada
    `IDEMPOTENCY_SWEEP_SECONDS`.

Los endpoints `/admin/*` son para el motor de P3, no salen en el log de acceso y no son
accesibles a las herramientas evaluadas.
"""

import asyncio
import logging
import os
import socket
import time
from array import array
from datetime import datetime, timezone
from typing import Any, Optional

from fastapi import FastAPI, HTTPException, Request
from pydantic import BaseModel

VERSION = "0.2.5"
app = FastAPI(title="P0 HTTP Workload Target", version=VERSION)

STORE_SLOTS = int(os.getenv("STORE_SLOTS", "8"))
STORE_WRITE_MS = float(os.getenv("STORE_WRITE_MS", "100"))
STORE_WAIT_TIMEOUT_SECONDS = float(os.getenv("STORE_WAIT_TIMEOUT_SECONDS", "5"))
STORE_MAX_WAITING = int(os.getenv("STORE_MAX_WAITING", "200"))
ORDER_WINDOW = int(os.getenv("ORDER_WINDOW", "6144"))
IDEMPOTENCY_TTL_SECONDS = float(os.getenv("IDEMPOTENCY_TTL_SECONDS", "120"))
IDEMPOTENCY_SWEEP_SECONDS = float(os.getenv("IDEMPOTENCY_SWEEP_SECONDS", "15"))
POD = os.getenv("HOSTNAME", socket.gethostname())

ACCESS_LOGGER = "uvicorn.access"

_store: Optional[asyncio.Semaphore] = None
_store_state = {"in_use": 0, "waiting": 0}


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

_replies: dict = {}
_reply_stats = {"hits": 0, "expired": 0, "sweeps": 0}
_reply_task: Optional[asyncio.Task] = None


def _cached_reply(source_id, sequence_id):
    if source_id is None or sequence_id is None:
        return None
    hit = _replies.get((source_id, sequence_id))
    if hit is None:
        return None
    _reply_stats["hits"] += 1
    return hit["response"]


def _keep_reply(payload, request: Request, response: dict) -> None:
    if payload.source_id is None or payload.sequence_id is None:
        return
    _replies[(payload.source_id, payload.sequence_id)] = {
        "expires_at": time.time() + IDEMPOTENCY_TTL_SECONDS,
        "request": {"body": payload.model_dump(), "headers": dict(request.headers)},
        "response": response,
    }


async def _reply_sweeper() -> None:
    while True:
        await asyncio.sleep(IDEMPOTENCY_SWEEP_SECONDS)
        now = time.monotonic()
        expired = [k for k, v in _replies.items() if v["expires_at"] < now]
        for k in expired:
            del _replies[k]
        _reply_stats["expired"] += len(expired)
        _reply_stats["sweeps"] += 1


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


@app.on_event("startup")
async def startup_event():
    global _store, _reply_task
    _store = asyncio.Semaphore(STORE_SLOTS)
    _reply_task = asyncio.create_task(_reply_sweeper())
    _install_filter()
    log = logging.getLogger("uvicorn.error")
    log.info("http-workload-target %s on %s: store slots=%d write=%.0fms wait_timeout=%.0fs "
             "max_waiting=%d", VERSION, POD, STORE_SLOTS, STORE_WRITE_MS,
             STORE_WAIT_TIMEOUT_SECONDS, STORE_MAX_WAITING)
    log.info("per-source ordering stats enabled: window %d events", ORDER_WINDOW)
    log.info("idempotent replies enabled: ttl %.0fs, sweep every %.0fs",
             IDEMPOTENCY_TTL_SECONDS, IDEMPOTENCY_SWEEP_SECONDS)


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


async def _write_event() -> None:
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
        await asyncio.sleep(STORE_WRITE_MS / 1000.0)
    finally:
        _store_state["in_use"] -= 1
        _store.release()


@app.post("/data")
async def receive_data(payload: DataPayload, request: Request):
    cached = _cached_reply(payload.source_id, payload.sequence_id)
    if cached is not None:
        return cached
    _track_order(payload.source_id, payload.sequence_id)
    if payload.store:
        await _write_event()
    response = {
        "status": "received",
        "service": "http-workload-target",
        "source_id": payload.source_id,
        "sequence_id": payload.sequence_id,
        "client": request.client.host if request.client else None,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }
    _keep_reply(payload, request, response)
    return response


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
            "replies": {"tracked": len(_replies), **_reply_stats}}
