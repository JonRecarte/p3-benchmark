"""P0 HTTP workload target, v0.2 (P3).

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

Los endpoints `/admin/*` son para el motor de P3, no salen en el log de acceso y no son
accesibles a las herramientas evaluadas.
"""

import asyncio
import logging
import os
import socket
import time
from datetime import datetime, timezone
from typing import Any, Optional

from fastapi import FastAPI, HTTPException, Request
from pydantic import BaseModel

VERSION = "0.2.1"
app = FastAPI(title="P0 HTTP Workload Target", version=VERSION)

STORE_SLOTS = int(os.getenv("STORE_SLOTS", "8"))
STORE_WRITE_MS = float(os.getenv("STORE_WRITE_MS", "100"))
STORE_WAIT_TIMEOUT_SECONDS = float(os.getenv("STORE_WAIT_TIMEOUT_SECONDS", "5"))
STORE_MAX_WAITING = int(os.getenv("STORE_MAX_WAITING", "200"))
POD = os.getenv("HOSTNAME", socket.gethostname())

ACCESS_LOGGER = "uvicorn.access"

_store: Optional[asyncio.Semaphore] = None
_store_state = {"in_use": 0, "waiting": 0}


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
    global _store
    _store = asyncio.Semaphore(STORE_SLOTS)
    _install_filter()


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
    if payload.store:
        await _write_event()
    return {
        "status": "received",
        "service": "http-workload-target",
        "source_id": payload.source_id,
        "sequence_id": payload.sequence_id,
        "client": request.client.host if request.client else None,
        "timestamp": datetime.now(timezone.utc).isoformat(),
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
            **_store_state}
