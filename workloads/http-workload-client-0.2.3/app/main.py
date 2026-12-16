"""P0 HTTP workload client, v0.2 (P3).

0.2.3 (10-12-2026): `CA_FILE` (opcional) es el certificado de la CA con que se valida el
servidor cuando `TARGET_URL` es https; sin `CA_FILE`, las CA del sistema (lo de aiohttp por
defecto). Con `TARGET_URL` http y sin `CA_FILE` se comporta exactamente como la 0.2.2.

Con la configuración por defecto hace lo mismo que la 0.1.0: un evento cada
`SEND_INTERVAL_SECONDS` (5 s) después de la respuesta anterior, timeout de 2 s, sin reintentos.
Añade:

  · DEMANDA CONTROLABLE: `rate_rps` > 0 pasa a tasa fija (bucle abierto), con como mucho
    `max_inflight` eventos en vuelo; lo que no cabe se descarta (`dropped`).
  · REINTENTOS: `max_retries` reintentos ante timeout, error de conexión o 5xx/429, con espera
    `retry_backoff_seconds` × 2^(n-1) (0 = inmediatos).
  · PUNTO DE CONTROL DE ENTRADA: `ingress_limit_rps` > 0 limita los intentos que salen hacia el
    target (cubeta de fichas); el intento que no tiene ficha se rechaza en local (`limited`).
  · EVENTOS PERSISTENTES: `store_events` añade `"store": true` al cuerpo (el target 0.2 los
    escribe en su almacén; la 0.1.0 ignora el campo).
  · MÉTRICAS PROMETHEUS en /metrics: lo que vive el client (intentos por resultado, latencia,
    reintentos, eventos, en vuelo).

Cliente HTTP: aiohttp y no httpx como la 0.1.0. Medido el 06-12-2026 en management: httpx gasta
~6,4 ms de CPU por petición y aiohttp ~1,8 ms; con httpx el client de edge (250m) no pasaba de
~30 peticiones/s. El timeout es TOTAL por intento (httpx lo aplicaba a cada fase por separado).

`/admin/config` es para el motor de P3: no sale en el log de acceso y no es accesible a las
herramientas evaluadas. `ttl_seconds` en un PUT hace que el client vuelva solo a los valores por
defecto pasado ese tiempo (0.2.1): la retirada no depende de que el motor siga vivo.
"""

import asyncio
import logging
import os
import socket
import ssl
import time
from datetime import datetime, timezone
from typing import Any, Dict, Optional

import aiohttp
from fastapi import FastAPI, HTTPException, Response
from prometheus_client import (CONTENT_TYPE_LATEST, Counter, Gauge, Histogram,
                               disable_created_metrics, generate_latest)

disable_created_metrics()

VERSION = "0.2.3"
app = FastAPI(title="P0 HTTP Workload Client", version=VERSION)

TARGET_URL = os.getenv(
    "TARGET_URL",
    "http://http-workload-target.p0-app.svc.clusterset.local:8080/data",
)
SOURCE_ID = os.getenv("SOURCE_ID", "edge-http-workload-client")
CA_FILE = os.getenv("CA_FILE", "")
POD = os.getenv("HOSTNAME", socket.gethostname())


def _bool(v: str) -> bool:
    return str(v).strip().lower() in ("1", "true", "yes", "on")


DEFAULTS: Dict[str, Any] = {
    "send_interval_seconds": float(os.getenv("SEND_INTERVAL_SECONDS", "5")),
    "request_timeout_seconds": float(os.getenv("REQUEST_TIMEOUT_SECONDS", "2")),
    "rate_rps": float(os.getenv("RATE_RPS", "0")),
    "max_inflight": int(os.getenv("MAX_INFLIGHT", "100")),
    "max_retries": int(os.getenv("MAX_RETRIES", "0")),
    "retry_backoff_seconds": float(os.getenv("RETRY_BACKOFF_SECONDS", "0")),
    "ingress_limit_rps": float(os.getenv("INGRESS_LIMIT_RPS", "0")),
    "store_events": _bool(os.getenv("STORE_EVENTS", "true")),
}
TYPES = {k: type(v) for k, v in DEFAULTS.items()}
LIMITS = {"rate_rps": (0, 5000), "max_inflight": (1, 5000), "max_retries": (0, 10),
          "send_interval_seconds": (0.01, 3600), "request_timeout_seconds": (0.05, 120),
          "retry_backoff_seconds": (0, 60), "ingress_limit_rps": (0, 5000)}
MAX_CONNECTIONS = 1000
# uvicorn cierra las conexiones ociosas a los 5 s (timeout_keep_alive) y el client envía cada 5 s:
# aiohttp reutilizaba una conexión recién cerrada por el servidor y fallaba con «Server
# disconnected» en ~1 de cada 2 envíos (medido el 06-12-2026 con la 0.2.1). httpx (0.1.0)
# comprobaba la conexión antes de reutilizarla. Con 2 s el client la suelta antes.
KEEPALIVE_SECONDS = 2.0

config: Dict[str, Any] = dict(DEFAULTS)

state: Dict[str, Any] = {
    "running": True,
    "target_url": TARGET_URL,
    "source_id": SOURCE_ID,
    "sent_requests": 0,
    "success_requests": 0,
    "failed_requests": 0,
    "last_status": None,
    "last_error": None,
    "last_send_timestamp": None,
}

# ------------------------------------------------------------------ métricas

REQUESTS = Counter("http_client_requests", "HTTP requests sent to the target (every attempt)",
                   ["outcome"])
LATENCY = Histogram("http_client_request_duration_seconds",
                    "Duration of each HTTP attempt to the target",
                    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.0, 5.0, 10.0))
RETRIES = Counter("http_client_retries", "Retried attempts")
EVENTS = Counter("http_client_events", "Events by final result", ["result"])
INFLIGHT = Gauge("http_client_inflight_events", "Events currently in flight")
for _o in ("success", "http_error", "timeout", "connection_error", "limited"):
    REQUESTS.labels(outcome=_o)
for _r in ("delivered", "failed", "dropped"):
    EVENTS.labels(result=_r)


# ------------------------------------------------------------------ log de acceso

class _HideAdmin(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        try:
            return not str(record.args[2]).startswith("/admin/")
        except Exception:
            return True


def _install_filter() -> None:
    lg = logging.getLogger("uvicorn.access")
    if not any(isinstance(f, _HideAdmin) for f in lg.filters):
        lg.addFilter(_HideAdmin())


_install_filter()


# ------------------------------------------------------------------ envío

class TokenBucket:
    """Cubeta de fichas sin espera: `take()` dice si hay ficha ahora."""

    def __init__(self):
        self.tokens = 0.0
        self.last = time.monotonic()

    def take(self, rate: float) -> bool:
        if rate <= 0:
            return True
        now = time.monotonic()
        self.tokens = min(max(rate, 1.0), self.tokens + (now - self.last) * rate)
        self.last = now
        if self.tokens >= 1.0:
            self.tokens -= 1.0
            return True
        return False


_ingress = TokenBucket()
_seq = [0]
_inflight = [0]
_config_changed: Optional[asyncio.Event] = None
_ttl: Dict[str, Any] = {"handle": None, "until": None}


def _payload() -> dict:
    _seq[0] += 1
    body = {
        "source_id": SOURCE_ID,
        "sequence_id": _seq[0],
        "payload": {
            "value": _seq[0],
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "type": "synthetic-http-event",
        },
    }
    if config["store_events"]:
        body["store"] = True
    return body


async def _attempt(session: aiohttp.ClientSession, body: dict) -> tuple[str, bool]:
    """Un intento. Devuelve (resultado, reintentable)."""
    if not _ingress.take(config["ingress_limit_rps"]):
        REQUESTS.labels(outcome="limited").inc()
        return "limited", False
    state["sent_requests"] += 1
    state["last_send_timestamp"] = datetime.now(timezone.utc).isoformat()
    t0 = time.monotonic()
    try:
        async with session.post(TARGET_URL, json=body, timeout=aiohttp.ClientTimeout(
                total=config["request_timeout_seconds"])) as r:
            status = r.status
            text = await r.text()
    except asyncio.TimeoutError as exc:
        outcome, retry, err, status = "timeout", True, f"timeout: {exc!r}", None
    except aiohttp.ClientError as exc:
        outcome, retry, err, status = "connection_error", True, str(exc) or repr(exc), None
    except Exception as exc:            # nada debe tumbar el bucle de envío
        outcome, retry, err, status = "connection_error", True, repr(exc), None
    else:
        if 200 <= status < 300:
            outcome, retry, err = "success", False, None
        else:
            outcome = "http_error"
            retry = status >= 500 or status == 429
            err = f"HTTP {status}: {text[:200]}"
    LATENCY.observe(time.monotonic() - t0)
    REQUESTS.labels(outcome=outcome).inc()
    state["last_status"] = status
    state["last_error"] = err
    if outcome == "success":
        state["success_requests"] += 1
    else:
        state["failed_requests"] += 1
    return outcome, retry


async def send_event(session: aiohttp.ClientSession) -> None:
    """Un evento con sus reintentos. Quien lo lanza ya ha sumado 1 a los eventos en vuelo."""
    body = _payload()
    try:
        attempt = 0
        while True:
            outcome, retry = await _attempt(session, body)
            if outcome == "success":
                EVENTS.labels(result="delivered").inc()
                return
            if not retry or attempt >= config["max_retries"]:
                EVENTS.labels(result="failed").inc()
                return
            attempt += 1
            RETRIES.inc()
            backoff = config["retry_backoff_seconds"]
            if backoff > 0:
                await asyncio.sleep(backoff * (2 ** (attempt - 1)))
    finally:
        _inflight[0] -= 1
        INFLIGHT.dec()


def _launch(session: aiohttp.ClientSession):
    _inflight[0] += 1
    INFLIGHT.inc()
    return send_event(session)


def _tls_context() -> Optional[ssl.SSLContext]:
    """Contexto TLS con la CA de `CA_FILE`; None = el de aiohttp por defecto (CA del sistema)."""
    if not CA_FILE:
        return None
    return ssl.create_default_context(cafile=CA_FILE)


async def sender_loop():
    tls = _tls_context()
    extra = {} if tls is None else {"ssl": tls}
    conector = aiohttp.TCPConnector(limit=MAX_CONNECTIONS, keepalive_timeout=KEEPALIVE_SECONDS,
                                    **extra)
    async with aiohttp.ClientSession(connector=conector) as session:
        next_t = time.monotonic()
        while True:
            if not state["running"]:
                await asyncio.sleep(0.5)
                next_t = time.monotonic()
                continue
            rate = config["rate_rps"]
            if rate <= 0:
                # como la 0.1.0: enviar, esperar la respuesta y dormir el intervalo
                _config_changed.clear()
                await _launch(session)
                try:        # un cambio de configuración (aunque llegue durante el envío) corta la espera
                    await asyncio.wait_for(_config_changed.wait(), config["send_interval_seconds"])
                except asyncio.TimeoutError:
                    pass
                next_t = time.monotonic()
                continue
            # tasa fija en bucle abierto
            next_t += 1.0 / rate
            delay = next_t - time.monotonic()
            if delay > 0:
                await asyncio.sleep(delay)
            elif delay < -1.0:
                next_t = time.monotonic()      # el bucle se ha quedado atrás: no recuperar ráfagas
            if _inflight[0] >= config["max_inflight"]:
                EVENTS.labels(result="dropped").inc()
                continue
            asyncio.create_task(_launch(session))


@app.on_event("startup")
async def startup_event():
    global _config_changed
    _config_changed = asyncio.Event()
    _install_filter()
    asyncio.create_task(sender_loop())


# ------------------------------------------------------------------ endpoints

@app.get("/health")
def health():
    return {
        "status": "ok",
        "service": "http-workload-client",
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }


@app.get("/status")
def status():
    return {
        "service": "http-workload-client",
        "timestamp": datetime.now(timezone.utc).isoformat(),
        **state,
        "send_interval_seconds": config["send_interval_seconds"],
        "request_timeout_seconds": config["request_timeout_seconds"],
    }


@app.get("/metrics")
def metrics():
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)


def _config_view() -> dict:
    ttl = None if _ttl["until"] is None else round(max(0.0, _ttl["until"] - time.monotonic()), 1)
    return {"pod": POD, "version": VERSION, "source_id": SOURCE_ID, "config": dict(config),
            "defaults": dict(DEFAULTS), "inflight": _inflight[0], "ttl_remaining_s": ttl,
            "is_default": config == DEFAULTS}


def _cancel_ttl() -> None:
    if _ttl["handle"] is not None:
        _ttl["handle"].cancel()
    _ttl["handle"] = _ttl["until"] = None


def _apply_defaults() -> None:
    _cancel_ttl()
    config.clear()
    config.update(DEFAULTS)
    if _config_changed is not None:
        _config_changed.set()


@app.get("/admin/config")
def get_config():
    return _config_view()


@app.put("/admin/config")
async def put_config(changes: Dict[str, Any]):
    changes = dict(changes)
    ttl = changes.pop("ttl_seconds", None)
    if ttl is not None:
        try:
            ttl = float(ttl)
        except (TypeError, ValueError):
            raise HTTPException(status_code=400, detail=f"bad ttl_seconds: {ttl!r}")
        if not 1 <= ttl <= 86400:
            raise HTTPException(status_code=400, detail="ttl_seconds out of range (1, 86400)")
    nuevo = dict(config)
    for k, v in changes.items():
        if k not in DEFAULTS:
            raise HTTPException(status_code=400, detail=f"unknown key: {k}")
        t = TYPES[k]
        try:
            v = _bool(v) if t is bool and isinstance(v, str) else t(v)
        except (TypeError, ValueError):
            raise HTTPException(status_code=400, detail=f"bad value for {k}: {v!r}")
        if k in LIMITS and not (LIMITS[k][0] <= v <= LIMITS[k][1]):
            raise HTTPException(status_code=400, detail=f"{k} out of range {LIMITS[k]}")
        nuevo[k] = v
    config.update(nuevo)
    if ttl is not None:
        _cancel_ttl()
        _ttl["handle"] = asyncio.get_running_loop().call_later(ttl, _apply_defaults)
        _ttl["until"] = time.monotonic() + ttl
    if _config_changed is not None:
        _config_changed.set()
    return _config_view()


@app.post("/admin/config/reset")
async def reset_config():
    _apply_defaults()
    return _config_view()
