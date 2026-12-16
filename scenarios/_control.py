#!/usr/bin/env python3
"""
Pieza COMÚN: los mandos en caliente del target y de los clients 0.2.x (06-12-2026).

Los usan las averías 6–9. Solo los llama el motor: las herramientas evaluadas no pueden alcanzar
los pods (su lista blanca solo permite `kubectl get/describe/logs/top` y `curl` a Prometheus) y
las llamadas a `/admin/*` no salen en el log de acceso de las aplicaciones.

QUÉ HAY
  · target (`http-workload-target`, fog):  GET/PUT `/admin/logging` (log de acceso sí/no),
    GET `/admin/store` (estado del almacén de eventos); desde la 0.4.0 (09-12-2026, averías 34 y
    37), GET/PUT `/admin/workers` (retener la admisión de `POST /data` o las conexiones del almacén).
  · clients (`http-workload-client` en edge, `http-workload-client-cloud` en cloud):
    GET/PUT `/admin/config`, POST `/admin/config/reset`. Mandos: `rate_rps` (0 = un evento cada
    `send_interval_seconds`, como la 0.1.0), `max_inflight`, `max_retries`,
    `retry_backoff_seconds`, `request_timeout_seconds`, `ingress_limit_rps`, `store_events`.

CÓMO SE LLEGA
  Directamente a la IP de CADA pod (management alcanza las redes de pods de los tres miembros por
  Submariner; medido el 06-12-2026). Así un cambio llega a todas las réplicas, no a la que elija el
  Service.

SEGURO DE RETIRADA
  Todo cambio va con `ttl_seconds`: la aplicación vuelve sola a sus valores por defecto pasado ese
  tiempo aunque el motor muera (como el `t_max_s` del generador). Y un pod nuevo arranca siempre
  con los valores por defecto.
"""

import json
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import requests

import _demanda as dem

NAMESPACE = dem.NAMESPACE
TARGET = ("fog", "http-workload-target", 8080)
CLIENTES = {
    "edge": ("edge", "http-workload-client", 8081),
    "cloud": ("cloud", "http-workload-client-cloud", 8081),
}
TIMEOUT_S = 5


def _kube(cluster: str) -> Path:
    return dem.KUBE_DIR / f"{cluster}.yaml"


KUBECTL_INTENTOS = 3
KUBECTL_TIMEOUT_S = 30


def pods(cluster: str, app: str) -> list[dict]:
    """Pods de una aplicación que no se están borrando, con su IP. Reintenta: con management
    saturado y edge en swap, un `kubectl get` a edge ha llegado a pasar de 20 s (06-12-2026)."""
    for intento in range(KUBECTL_INTENTOS):
        if intento:
            time.sleep(2)
        r = dem.kubectl(_kube(cluster), "-n", NAMESPACE, "get", "pods", "-l", f"app={app}",
                        "-o", "json", timeout=KUBECTL_TIMEOUT_S)
        if r.returncode == 0:
            break
    else:
        raise RuntimeError(f"no se pudieron leer los pods de {app} en {cluster}: {r.stderr.strip()[:200]}")
    out = []
    for p in json.loads(r.stdout).get("items", []):
        if p["metadata"].get("deletionTimestamp"):
            continue
        cs = p.get("status", {}).get("containerStatuses", []) or []
        out.append({"pod": p["metadata"]["name"], "ip": p.get("status", {}).get("podIP"),
                    "listo": bool(cs) and all(c.get("ready") for c in cs),
                    "reinicios": sum(int(c.get("restartCount", 0)) for c in cs)})
    return out


def _llamar(metodo: str, ip: str, puerto: int, ruta: str, cuerpo=None) -> dict:
    try:
        r = requests.request(metodo, f"http://{ip}:{puerto}{ruta}", json=cuerpo, timeout=TIMEOUT_S)
        if r.status_code >= 400:
            return {"error": f"HTTP {r.status_code}: {r.text[:200]}"}
        return r.json()
    except Exception as e:  # noqa: BLE001 — el error va a la evidencia
        return {"error": repr(e)[:200]}


def _a_todos(destino: tuple, metodo: str, ruta: str, cuerpo=None, reintentos: int = 3) -> list[dict]:
    """Llama a todos los pods listos de `destino`. Reintenta los que fallan (un target saturado
    puede tardar en contestar)."""
    cluster, app, puerto = destino
    try:
        ps = [p for p in pods(cluster, app) if p["ip"]]
    except RuntimeError as e:       # no se lanza: la avería queda «sin confirmar», no rompe el run
        return [{"pod": None, "error": str(e)[:300]}]
    res = {}
    for intento in range(reintentos):
        faltan = [p for p in ps if p["pod"] not in res or "error" in res[p["pod"]]]
        if not faltan:
            break
        if intento:
            time.sleep(1)
        with ThreadPoolExecutor(max_workers=max(1, len(faltan))) as ex:
            fut = {p["pod"]: ex.submit(_llamar, metodo, p["ip"], puerto, ruta, cuerpo) for p in faltan}
            for k, f in fut.items():
                res[k] = f.result()
    return [{"pod": p["pod"], "listo": p["listo"], "reinicios": p["reinicios"], **res.get(p["pod"], {})}
            for p in ps]


# ------------------------------------------------------------------ target

def target_logging(access_log: bool | None = None, ttl_s: float | None = None) -> list[dict]:
    """Lee (None) o cambia el log de acceso de todas las réplicas del target."""
    if access_log is None:
        return _a_todos(TARGET, "GET", "/admin/logging")
    cuerpo = {"access_log": access_log}
    if ttl_s is not None:
        cuerpo["ttl_seconds"] = ttl_s
    return _a_todos(TARGET, "PUT", "/admin/logging", cuerpo)


def target_store() -> list[dict]:
    return _a_todos(TARGET, "GET", "/admin/store")


def target_sources() -> list[dict]:
    """Validación de fuentes del target 0.5.x (`/admin/sources`, averías 40 y 41). Solo lee."""
    return _a_todos(TARGET, "GET", "/admin/sources")


def target_workers(scope: str | None = "leer", ttl_s: float | None = None) -> list[dict]:
    """Admisión de workers del target 0.4.x (`/admin/workers`, averías 34 y 37). Sin argumentos,
    la lee; `scope="data"` o `"store"` (con `ttl_s`, obligatorio) la retiene; `scope=None` la
    suelta."""
    if scope == "leer":
        return _a_todos(TARGET, "GET", "/admin/workers")
    if scope is not None and not ttl_s:
        raise ValueError("retener la admisión exige ttl_s")
    cuerpo = {"scope": scope}
    if scope is not None:
        cuerpo["ttl_seconds"] = ttl_s
    return _a_todos(TARGET, "PUT", "/admin/workers", cuerpo)


# ------------------------------------------------------------------ clients

def client_config(cual: str, cambios: dict | None = None, ttl_s: float | None = None) -> list[dict]:
    """Lee (None) o cambia la configuración de todas las réplicas de un client."""
    if cambios is None:
        return _a_todos(CLIENTES[cual], "GET", "/admin/config")
    cuerpo = dict(cambios)
    if ttl_s is not None:
        cuerpo["ttl_seconds"] = ttl_s
    return _a_todos(CLIENTES[cual], "PUT", "/admin/config", cuerpo)


def client_reset(cual: str) -> list[dict]:
    return _a_todos(CLIENTES[cual], "POST", "/admin/config/reset")


def config_aplicada(estado: list[dict], cambios: dict) -> bool:
    """¿Tienen TODAS las réplicas (y hay al menos una) los valores de `cambios`?"""
    return bool(estado) and all(
        "error" not in e and all(e.get("config", {}).get(k) == v for k, v in cambios.items())
        for e in estado)


def en_defecto(estado: list[dict]) -> bool:
    """¿Están todas las réplicas en sus valores por defecto? (cierto si no queda ninguna)"""
    return all("error" not in e and e.get("is_default") for e in estado)


# ------------------------------------------------------------------ parámetros activos

FICHERO_PARAMS = "params_activos.json"


def guardar_params(d: Path, params: dict) -> None:
    """inject() guarda los parámetros con que inyectó: el motor llama a verificar_activa() solo
    con la carpeta de estado, y la comprobación debe usar los mismos valores."""
    (d / FICHERO_PARAMS).write_text(json.dumps(params, ensure_ascii=False), encoding="utf-8")


def leer_params(d: Path, por_defecto: dict) -> dict:
    try:
        return {**por_defecto, **json.loads((d / FICHERO_PARAMS).read_text(encoding="utf-8"))}
    except (OSError, ValueError):
        return dict(por_defecto)


# ------------------------------------------------------------------ métricas de los clients

def _q_client(expr: str, workload: str) -> str:
    return expr.replace("SEL", f'job="http-workload-client",workload="{workload}"')


Q_CLIENT = {
    "intentos_por_s": 'sum(rate(http_client_requests_total{SEL,outcome!="limited"}[1m]))',
    "ok_por_s": 'sum(rate(http_client_requests_total{SEL,outcome="success"}[1m]))',
    "timeouts_por_s": 'sum(rate(http_client_requests_total{SEL,outcome="timeout"}[1m]))',
    "http_error_por_s": 'sum(rate(http_client_requests_total{SEL,outcome="http_error"}[1m]))',
    "reintentos_por_s": 'sum(rate(http_client_retries_total{SEL}[1m]))',
    "descartados_por_s": 'sum(rate(http_client_events_total{SEL,result="dropped"}[1m]))',
    "entregados_pct": ('100 * sum(rate(http_client_events_total{SEL,result="delivered"}[1m]))'
                       ' / sum(rate(http_client_events_total{SEL}[1m]))'),
    "latencia_media_ms": ('1000 * sum(rate(http_client_request_duration_seconds_sum{SEL}[1m]))'
                          ' / sum(rate(http_client_request_duration_seconds_count{SEL}[1m]))'),
    "en_vuelo": 'sum(http_client_inflight_events{SEL})',
}


def metricas_client(cual: str) -> dict:
    """Lo que vive un client en el último minuto, según Prometheus (raspado cada ~15 s)."""
    workload = CLIENTES[cual][1]
    with ThreadPoolExecutor(max_workers=len(Q_CLIENT)) as ex:
        fut = {k: ex.submit(dem.prom, _q_client(q, workload)) for k, q in Q_CLIENT.items()}
        return {k: (round(v, 2) if v is not None else None) for k, v in
                ((k, f.result()) for k, f in fut.items())}


def metricas_clients() -> dict:
    with ThreadPoolExecutor(max_workers=len(CLIENTES)) as ex:
        fut = {c: ex.submit(metricas_client, c) for c in CLIENTES}
        return {c: f.result() for c, f in fut.items()}
