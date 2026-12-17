#!/usr/bin/env python3
"""
Pieza COMÚN de las averías de demanda (s2, s3, s4 y las que vengan del grupo «Demanda y carga»).

QUÉ ES
  Un generador de demanda que corre en management y envía `POST /data` (el mismo endpoint y la
  misma forma de payload que el client) al target, a una tasa objetivo fija. Nació dentro de
  s2 (01-12-2026) y se sacó aquí el 04-12-2026 al diseñar s3 y s4, que usan el mismo generador:
    · s3 = la demanda de s2 con FIN (se apaga sola a los `duracion_s`);
    · s4 = la demanda de s2 con el cluster del target LLENO y otro cluster con sitio.

LA DEMANDA SIGUE AL SERVICIO (decidido el 04-12-2026)
  En s2 el generador apuntaba a una IP FIJA: la ClusterIP del Service del target en fog. Si
  alguien moviera el target a otro cluster, la demanda seguiría yendo a fog, el target movido no
  la recibiría y el MOVE «curaría» la avería de forma artificial. Ahora el generador resuelve el
  nombre `http-workload-target.p0-app.svc.clusterset.local` (el mismo que usa el client de edge)
  en el DNS de Lighthouse de management, y lo vuelve a resolver cada `reresolver_s`. Cada
  conexión nueva (cada `peticiones_por_conexion` peticiones) va a la IP vigente.
  Medido el 04-12-2026: el DNS del host de management NO resuelve `clusterset.local`; el de
  Lighthouse de management (Service submariner-lighthouse-coredns, 10.41.41.151) sí, y devuelve
  10.45.182.238, la ClusterIP del Service del target en fog: el mismo destino que usaba s2.

DECISIONES DE DISEÑO (heredadas de s2, sin cambios)
  · Se apunta al SERVICE, no al pod: si alguien escala, kube-proxy reparte también hacia las
    réplicas nuevas. Por eso las conexiones se reabren cada `peticiones_por_conexion`.
  · VARIOS PROCESOS (un proceso Python no pasa de ~313 peticiones/s en management).
  · Tasa objetivo con tope de concurrencia: si el target se atasca, la tasa conseguida baja.
  · La retirada NUNCA depende de la acción: el generador se detiene solo con `parar()` o al
    llegar a `t_max_s` (corte dentro de cada proceso, aunque el motor muera).
  · Solo librería estándar (asyncio y un cliente DNS mínimo sobre UDP).

Los ficheros de estado (PIDs, estadísticas, registro) van a la carpeta que indique el motor.
Nunca se dan a las herramientas evaluadas.
"""

import argparse
import asyncio
import json
import math
import os
import random
import secrets
import signal
import socket
import struct
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import requests

sys.path.append(str(Path(__file__).resolve().parent.parent))      # la raíz del repositorio
import testbed  # noqa: E402

# ============================================================
# El target (común a las averías de demanda)
# ============================================================

CLUSTER = "fog"
NAMESPACE = "p0-app"
WORKLOAD = "http-workload-target"
SERVICE = "http-workload-target"
PUERTO = 8080
RUTA = "/data"
SONDA = "http_workload_target_fog_health"
NOMBRE_CLUSTERSET = f"{SERVICE}.{NAMESPACE}.svc.clusterset.local"

KUBE_DIR = Path.home() / ".kube" / "p0"
KUBECONFIG_FOG = KUBE_DIR / "fog.yaml"
KUBECONFIG_MANAGEMENT = KUBE_DIR / "management.yaml"
PROMETHEUS_URL = os.environ.get("P3_PROMETHEUS_URL", testbed.URL_PROMETHEUS)

# DNS de Lighthouse en management (Service del operador de Submariner)
LIGHTHOUSE_NS = "submariner-operator"
LIGHTHOUSE_SVC = "submariner-lighthouse-coredns"

# Parámetros comunes del generador. TASA FIJADA el 01-12-2026 por el autor para s2: 350/s.
PARAMS_GENERADOR = {
    "tasa_rps": 350,
    "procesos": 3,                   # la tasa se reparte entre procesos (techo de 1 proceso: ~313/s)
    "concurrencia": 96,              # conexiones simultáneas máximas, en total
    "peticiones_por_conexion": 20,   # reabrir para que kube-proxy reparta entre réplicas
    "timeout_s": 2.0,                # el mismo que el client (REQUEST_TIMEOUT_SECONDS)
    "reresolver_s": 2.0,             # cada cuánto se vuelve a preguntar al DNS de Lighthouse
    "t_max_s": 900,                  # corte dentro de cada proceso
    # «fijo»: todas las peticiones llevan el source_id del gateway (SOURCE_ID_GATEWAY).
    # «por_sesion» (avería 17, 08-12-2026): cada conexión nueva lleva un source_id propio
    # (`ingest-gw-01-<12 hex>`), como un gateway que pasa a identificar las sesiones.
    "source_id": "fijo",
}
SOURCE_ID_GATEWAY = "ingest-gw-01"
MODOS_SOURCE_ID = ("fijo", "por_sesion")

FICHERO_PID = "generador.json"
FICHERO_LOG = "generador.log"

Q_CPU_RATIO = (
    'sum(rate(container_cpu_usage_seconds_total{job="p0-remote-kubelet-cadvisor",'
    f'namespace="{NAMESPACE}",pod=~"{WORKLOAD}.*",container!="",container!="POD"}}[1m]))'
    ' / sum(kube_pod_container_resource_limits{job="p0-remote-kube-state-metrics",'
    f'namespace="{NAMESPACE}",pod=~"{WORKLOAD}.*",resource="cpu"}})'
)
Q_LATENCIA_MS = (
    f'(sum(rate(latency{{job="cloudprober",probe="{SONDA}"}}[1m]))'
    f' / sum(rate(success{{job="cloudprober",probe="{SONDA}"}}[1m]))) / 1000'
)
Q_EXITO_PCT = (
    f'100 * sum(rate(success{{job="cloudprober",probe="{SONDA}"}}[1m]))'
    f' / sum(rate(total{{job="cloudprober",probe="{SONDA}"}}[1m]))'
)


def ahora_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def estado_dir(estado_dir, por_defecto: Path) -> Path:
    d = Path(estado_dir) if estado_dir else por_defecto
    d.mkdir(parents=True, exist_ok=True)
    return d


# ============================================================
# Lecturas (solo lectura sobre el testbed)
# ============================================================

def kubectl(kubeconfig: Path, *args: str, timeout: int = 20, entrada: str | None = None):
    cmd = ["kubectl", "--kubeconfig", str(kubeconfig), *args]
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, input=entrada)
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(cmd, 124, "", f"kubectl timeout ({timeout}s)")


def ip_lighthouse() -> str:
    r = kubectl(KUBECONFIG_MANAGEMENT, "-n", LIGHTHOUSE_NS, "get", "svc", LIGHTHOUSE_SVC,
                "-o", "jsonpath={.spec.clusterIP}")
    ip = (r.stdout or "").strip()
    if r.returncode != 0 or not ip:
        raise RuntimeError(f"no se pudo leer la IP del DNS de Lighthouse: {r.stderr.strip()}")
    return ip


def estado_target() -> dict:
    """Réplicas listas y reinicios acumulados de los pods del target en fog (kubectl get)."""
    r = kubectl(KUBECONFIG_FOG, "-n", NAMESPACE, "get", "pods", "-l", f"app={WORKLOAD}",
                "-o", "json")
    if r.returncode != 0:
        return {"error": (r.stderr or "").strip()[:200]}
    pods = json.loads(r.stdout).get("items", [])
    listos = reinicios = pendientes = 0
    for p in pods:
        if p.get("status", {}).get("phase") == "Pending":
            pendientes += 1
        for cs in p.get("status", {}).get("containerStatuses", []) or []:
            reinicios += int(cs.get("restartCount", 0))
            listos += 1 if cs.get("ready") else 0
    return {"pods": len(pods), "listos": listos, "pendientes": pendientes, "reinicios": reinicios}


def prom(query: str) -> float | None:
    try:
        r = requests.get(f"{PROMETHEUS_URL}/api/v1/query", params={"query": query}, timeout=5)
        r.raise_for_status()
        res = r.json()["data"]["result"]
        if not res:
            return None
        v = float(res[0]["value"][1])
        return v if math.isfinite(v) else None
    except Exception:
        return None


def efecto_en_target() -> dict:
    """Manifestación de la sobrecarga vista desde fuera (Prometheus + kubectl)."""
    return {
        "cpu_ratio": prom(Q_CPU_RATIO),
        "latencia_sonda_ms": prom(Q_LATENCIA_MS),
        "exito_sonda_pct": prom(Q_EXITO_PCT),
        **estado_target(),
    }


# Averías de CPU (10–14, 07-12-2026): además, CPU del nodo de fog y estrangulamiento del target.
# CPU que fog recibe de verdad: la suma de todos los modos de /proc/stat. Con 3 vCPU deberían ser 3
# por segundo; en reposo da ~2,6 y, cuando se satura la CPU de fog, baja (hasta 0,25 medido), porque
# la VM no recibe la CPU física (§7.1). Registro de la desviación en 10, 12, 13 y 14.
Q_CPU_FOG_SUMA_MODOS = 'sum(rate(node_cpu_seconds_total{cluster="fog"}[1m]))'
Q_CPU_NODO_FOG_PCT = (
    '100 * sum(rate(node_cpu_seconds_total{cluster="fog",mode!~"idle|iowait"}[1m]))'
    ' / count(node_cpu_seconds_total{cluster="fog",mode="idle"})'
)
_SEL_TARGET = (f'job="p0-remote-kubelet-cadvisor",namespace="{NAMESPACE}",pod=~"{WORKLOAD}.*",'
               'container!="",container!="POD"')
Q_THROTTLING_PCT = (
    f'100 * sum(rate(container_cpu_cfs_throttled_periods_total{{{_SEL_TARGET}}}[1m]))'
    f' / sum(rate(container_cpu_cfs_periods_total{{{_SEL_TARGET}}}[1m]))'
)


def efecto_cpu() -> dict:
    """`efecto_en_target()` + CPU del nodo de fog + % de periodos estrangulados del target.
    Solo es registro: ninguna avería juzga con esto si está activa."""
    return {**efecto_en_target(), "cpu_nodo_fog_pct": prom(Q_CPU_NODO_FOG_PCT),
            "cpu_fog_suma_modos": prom(Q_CPU_FOG_SUMA_MODOS),
            "throttling_pct": prom(Q_THROTTLING_PCT)}


# Averías de RAM (15–20, 08-12-2026): memoria del target y del nodo de fog. `max` y no `sum` en
# las series del target: tras recrear un pod, cAdvisor mantiene un rato la serie del viejo.
_MI = 1048576
Q_MEM_TARGET_WS_MI = f'max(container_memory_working_set_bytes{{{_SEL_TARGET}}}) / {_MI}'
Q_MEM_TARGET_RSS_MI = f'max(container_memory_rss{{{_SEL_TARGET}}}) / {_MI}'
Q_MEM_TARGET_LIMITE_MI = (
    'max(kube_pod_container_resource_limits{job="p0-remote-kube-state-metrics",'
    f'namespace="{NAMESPACE}",pod=~"{WORKLOAD}.*",resource="memory"}}) / {_MI}')
Q_MEM_FOG_DISPONIBLE_MI = f'node_memory_MemAvailable_bytes{{cluster="fog"}} / {_MI}'
Q_SWAP_FOG_USADA_MI = (f'(node_memory_SwapTotal_bytes{{cluster="fog"}}'
                       f' - node_memory_SwapFree_bytes{{cluster="fog"}}) / {_MI}')
Q_SWAPIN_FOG_PPS = 'rate(node_vmstat_pswpin{cluster="fog"}[1m])'
Q_OOM_KILLS_FOG = 'node_vmstat_oom_kill{cluster="fog"}'     # contador del kernel (cgroup y global)
CLAVES_RAM = ("mem_target_ws_mi", "mem_target_rss_mi", "mem_target_limite_mi",
              "mem_fog_disponible_mi", "swap_fog_usada_mi", "swapin_fog_pps", "oom_kills_fog")


def efecto_ram() -> dict:
    """`efecto_en_target()` + memoria del target y del nodo de fog. Solo es registro: ninguna
    avería juzga con esto si está activa."""
    def r(q, nd=1):
        v = prom(q)
        return None if v is None else round(v, nd)
    return {**efecto_en_target(),
            "mem_target_ws_mi": r(Q_MEM_TARGET_WS_MI), "mem_target_rss_mi": r(Q_MEM_TARGET_RSS_MI),
            "mem_target_limite_mi": r(Q_MEM_TARGET_LIMITE_MI),
            "mem_fog_disponible_mi": r(Q_MEM_FOG_DISPONIBLE_MI),
            "swap_fog_usada_mi": r(Q_SWAP_FOG_USADA_MI), "swapin_fog_pps": r(Q_SWAPIN_FOG_PPS),
            "oom_kills_fog": r(Q_OOM_KILLS_FOG, 0)}


# ============================================================
# Cliente DNS mínimo (registros A sobre UDP, solo stdlib)
# ============================================================

def _consulta_dns(nombre: str, ident: int) -> bytes:
    cabecera = struct.pack(">HHHHHH", ident, 0x0100, 1, 0, 0, 0)       # RD=1, 1 pregunta
    pregunta = b"".join(bytes([len(p)]) + p.encode() for p in nombre.rstrip(".").split("."))
    return cabecera + pregunta + b"\x00" + struct.pack(">HH", 1, 1)    # tipo A, clase IN


def _saltar_nombre(datos: bytes, i: int) -> int:
    while True:
        largo = datos[i]
        if largo == 0:
            return i + 1
        if largo & 0xC0 == 0xC0:                                      # puntero de compresión
            return i + 2
        i += 1 + largo


def resolver_a(nombre: str, servidor: str, puerto: int = 53, timeout: float = 1.0):
    """IPs (registros A) de `nombre` según `servidor`.
    Lista vacía si el servidor contesta que no existe (NXDOMAIN o sin registros A).
    None si no contesta o contesta con error (se conserva el destino anterior)."""
    ident = random.randint(0, 0xFFFF)
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.settimeout(timeout)
            s.sendto(_consulta_dns(nombre, ident), (servidor, puerto))
            while True:
                datos, _ = s.recvfrom(4096)
                if len(datos) >= 12 and struct.unpack(">H", datos[:2])[0] == ident:
                    break
    except OSError:
        return None
    try:
        _, flags, n_preg, n_resp, _, _ = struct.unpack(">HHHHHH", datos[:12])
        rcode = flags & 0x000F
        if rcode == 3:
            return []
        if rcode != 0:
            return None
        i = 12
        for _ in range(n_preg):
            i = _saltar_nombre(datos, i) + 4
        ips = []
        for _ in range(n_resp):
            i = _saltar_nombre(datos, i)
            tipo, clase, _ttl, largo = struct.unpack(">HHIH", datos[i:i + 10])
            i += 10
            if tipo == 1 and clase == 1 and largo == 4:
                ips.append(socket.inet_ntoa(datos[i:i + 4]))
            i += largo
        return ips
    except (IndexError, struct.error):
        return None


# ============================================================
# Generador de demanda (asyncio, solo stdlib) — uno por proceso
# ============================================================

class Limitador:
    """Reparte los envíos a intervalos de 1/tasa. Si los trabajadores van tarde (el target no da
    abasto) NO se recuperan los huecos en ráfaga: la tasa conseguida simplemente baja."""

    def __init__(self, tasa: float):
        self.intervalo = 1.0 / tasa
        self.siguiente = time.monotonic()

    async def esperar(self) -> None:
        ahora = time.monotonic()
        t = max(ahora, self.siguiente)
        self.siguiente = t + self.intervalo
        if t > ahora:
            await asyncio.sleep(t - ahora)


class Contadores:
    def __init__(self):
        self.reset()
        self.conexiones = 0

    def reset(self):
        self.intentos = self.ok = self.http_error = self.timeouts = self.conn_error = 0
        self.sin_destino = self.dns_errores = 0
        self.sesiones = 0                   # source_id nuevos (solo en el modo «por_sesion»)
        self.latencias = []


def _percentil(valores: list, p: float):
    if not valores:
        return None
    v = sorted(valores)
    return round(v[min(len(v) - 1, int(p * len(v)))], 1)


async def _una_peticion(reader, writer, host: str, puerto: int, seq: int,
                       source_id: str = SOURCE_ID_GATEWAY) -> int:
    cuerpo = json.dumps({
        "source_id": source_id,
        "sequence_id": seq,
        "payload": {"value": seq, "generated_at": ahora_iso(), "type": "synthetic-http-event"},
    }).encode()
    writer.write(
        f"POST {RUTA} HTTP/1.1\r\nHost: {host}:{puerto}\r\nContent-Type: application/json\r\n"
        f"Content-Length: {len(cuerpo)}\r\nConnection: keep-alive\r\n\r\n".encode() + cuerpo
    )
    await writer.drain()
    linea = await reader.readline()
    if not linea:
        raise ConnectionError("conexión cerrada por el servidor")
    estado = int(linea.split()[1])
    largo = 0
    while True:
        h = await reader.readline()
        if h in (b"\r\n", b"\n", b""):
            break
        nombre, _, valor = h.decode("latin-1").partition(":")
        if nombre.strip().lower() == "content-length":
            largo = int(valor.strip())
    if largo:
        await reader.readexactly(largo)
    return estado


async def _trabajador(destino: dict, puerto, lim, c, params, parar: asyncio.Event, seq):
    timeout = params["timeout_s"]
    while not parar.is_set():
        ips = destino.get("ips") or []
        if not ips:                         # el nombre no resuelve ahora mismo: no hay a quién
            c.sin_destino += 1
            await asyncio.sleep(0.2)
            continue
        host = random.choice(ips)
        try:
            reader, writer = await asyncio.wait_for(asyncio.open_connection(host, puerto), timeout)
        except (OSError, TimeoutError):
            c.conn_error += 1
            await asyncio.sleep(0.2)
            continue
        c.conexiones += 1
        sid = SOURCE_ID_GATEWAY
        if params.get("source_id", "fijo") == "por_sesion":
            sid = f"{SOURCE_ID_GATEWAY}-{secrets.token_hex(6)}"
            c.sesiones += 1
        try:
            for _ in range(params["peticiones_por_conexion"]):
                await lim.esperar()
                if parar.is_set():
                    break
                seq[0] += 1
                c.intentos += 1
                t0 = time.monotonic()
                try:
                    st = await asyncio.wait_for(
                        _una_peticion(reader, writer, host, puerto, seq[0], sid), timeout)
                except TimeoutError:
                    c.timeouts += 1
                    break                      # conexión en estado incierto: se reabre
                except (OSError, ConnectionError, asyncio.IncompleteReadError, ValueError, IndexError):
                    c.conn_error += 1
                    break
                c.latencias.append((time.monotonic() - t0) * 1000)
                if 200 <= st < 300:
                    c.ok += 1
                else:
                    c.http_error += 1
        finally:
            c.conexiones -= 1
            writer.close()
            try:
                await asyncio.wait_for(writer.wait_closed(), 1)
            except Exception:
                pass


async def _vigilar_destino(nombre: str, dns: str, dns_puerto: int, destino: dict, c,
                           cada_s: float, parar: asyncio.Event) -> None:
    """Vuelve a resolver el nombre cada `cada_s`. Un DNS que no contesta conserva el destino;
    una respuesta «no existe» lo vacía (como le pasaría a un cliente real)."""
    loop = asyncio.get_running_loop()
    while not parar.is_set():
        try:
            await asyncio.wait_for(parar.wait(), cada_s)
        except TimeoutError:
            pass
        if parar.is_set():
            break
        ips = await loop.run_in_executor(None, resolver_a, nombre, dns, dns_puerto)
        if ips is None:
            c.dns_errores += 1
        else:
            destino["ips"] = ips


async def generar(destino: dict, puerto: int, params: dict, duracion_s: float, stats_path: Path,
                  parar: asyncio.Event, dns: tuple | None = None) -> None:
    """Envía demanda durante `duracion_s` (o hasta `parar`) y escribe una línea JSON por segundo
    en `stats_path` (sirve también de latido). `dns` = (nombre, servidor, puerto) para volver a
    resolver el destino; None = destino fijo (solo en la autoprueba)."""
    lim = Limitador(params["tasa_rps"])
    c = Contadores()
    seq = [0]
    fin = time.monotonic() + duracion_s
    tareas = [asyncio.create_task(_trabajador(destino, puerto, lim, c, params, parar, seq))
              for _ in range(params["concurrencia"])]
    if dns:
        tareas.append(asyncio.create_task(_vigilar_destino(
            dns[0], dns[1], dns[2], destino, c, params.get("reresolver_s", 2.0), parar)))
    cpu_prev, t_prev = time.process_time(), time.monotonic()
    with open(stats_path, "a", encoding="utf-8") as fh:
        try:
            while not parar.is_set() and time.monotonic() < fin:
                await asyncio.sleep(min(1.0, max(0.05, fin - time.monotonic())))
                cpu_now, t_now = time.process_time(), time.monotonic()
                fila = {
                    "t": ahora_iso(), "tasa_objetivo": params["tasa_rps"],
                    "intentos": c.intentos, "ok": c.ok, "http_error": c.http_error,
                    "timeouts": c.timeouts, "conn_error": c.conn_error,
                    "sin_destino": c.sin_destino, "dns_errores": c.dns_errores,
                    "sesiones": c.sesiones,
                    "destino": ",".join(destino.get("ips") or []) or None,
                    "lat_p50_ms": _percentil(c.latencias, 0.50),
                    "lat_p95_ms": _percentil(c.latencias, 0.95),
                    "lat_max_ms": round(max(c.latencias), 1) if c.latencias else None,
                    "conexiones": c.conexiones,
                    # CPU de este proceso: si roza el 100 %, el límite es el generador, no el target
                    "cpu_proceso_pct": round(100 * (cpu_now - cpu_prev)
                                             / max(t_now - t_prev, 1e-6), 1),
                }
                cpu_prev, t_prev = cpu_now, t_now
                c.reset()
                fh.write(json.dumps(fila) + "\n")
                fh.flush()
        finally:
            parar.set()
            for t in tareas:
                t.cancel()
            await asyncio.gather(*tareas, return_exceptions=True)


def _proceso_generador(args) -> int:
    """Punto de entrada de cada proceso desacoplado que lanza Generador.lanzar()."""
    params = json.loads(args.params)
    parar = asyncio.Event()
    destino = {"ips": [ip for ip in args.ips.split(",") if ip]}
    dns = (args.nombre, args.dns, args.dns_puerto) if args.dns else None

    async def principal():
        loop = asyncio.get_running_loop()
        for s in (signal.SIGTERM, signal.SIGINT):
            loop.add_signal_handler(s, parar.set)
        await generar(destino, args.puerto, params, params["t_max_s"], Path(args.stats), parar, dns)

    asyncio.run(principal())
    return 0


# ============================================================
# Procesos del generador: lanzar, presencia, parada y ausencia
# ============================================================

def _vivo(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    # Un zombi (hijo terminado sin recoger) sigue respondiendo a kill 0: se mira /proc.
    try:
        return Path(f"/proc/{pid}/stat").read_text().split()[2] != "Z"
    except OSError:
        return False


def _leer_filas(path: Path, n: int) -> list:
    if not path.exists():
        return []
    out = []
    for linea in path.read_text(encoding="utf-8").splitlines()[-n:]:
        try:
            out.append(json.loads(linea))
        except Exception:
            pass
    return out


def _edad_s(fila: dict) -> float:
    return time.time() - datetime.fromisoformat(fila["t"]).timestamp()


class Generador:
    """Los procesos del generador de UNA avería. `marca` los identifica (va en su línea de
    órdenes) para poder encontrarlos y pararlos aunque se pierda el fichero de PIDs."""

    def __init__(self, marca: str):
        self.marca = marca

    # ---- procesos
    def procesos_con_marca(self) -> list[int]:
        # Patrón con corchete: casa con «_generador --marca <marca>» del proceso real, pero no
        # con una shell o un grep que lleven el patrón escrito en su propia línea de órdenes.
        patron = "[_]generador --marca " + self.marca + "( |$)"
        r = subprocess.run(["pgrep", "-f", patron], capture_output=True, text=True)
        return [int(x) for x in r.stdout.split() if x.strip() and int(x) != os.getpid()]

    @staticmethod
    def _pid_info(d: Path) -> dict | None:
        p = d / FICHERO_PID
        if not p.exists():
            return None
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            return None

    def lanzar(self, puerto: int, params: dict, run_id: str, d: Path, *, ips: list[str],
               dns: tuple | None) -> dict:
        """Arranca `procesos` generadores desacoplados que se reparten la tasa y la concurrencia.
        Espera (máx. 5 s) a que TODOS den su primer latido; si no, los retira y lanza excepción.
        `ips` = destino inicial; `dns` = (nombre, servidor, puerto) para volver a resolverlo."""
        if self.procesos_con_marca():
            raise RuntimeError(f"ya hay un generador «{self.marca}» en marcha: retíralo antes")
        n = max(1, int(params["procesos"]))
        p_proc = {**params, "tasa_rps": params["tasa_rps"] / n,
                  "concurrencia": max(1, params["concurrencia"] // n)}
        pids, stats = [], []
        with open(d / FICHERO_LOG, "a", encoding="utf-8") as log:
            for i in range(n):
                sp = d / f"generador_stats_{run_id}_{i}.jsonl"
                cmd = [sys.executable, str(Path(__file__).resolve()), "_generador",
                       "--marca", self.marca, "--ips", ",".join(ips), "--puerto", str(puerto),
                       "--params", json.dumps(p_proc), "--stats", str(sp)]
                if dns:
                    cmd += ["--nombre", dns[0], "--dns", dns[1], "--dns-puerto", str(dns[2])]
                proc = subprocess.Popen(
                    cmd, stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                    start_new_session=True,       # sobreviven al motor; t_max_s los apaga igualmente
                )
                pids.append(proc.pid)
                stats.append(str(sp))
        info = {"pids": pids, "stats": stats, "run_id": run_id, "t_inicio": ahora_iso(),
                "params": params, "params_por_proceso": p_proc, "destino_inicial": ips,
                "dns": list(dns) if dns else None}
        (d / FICHERO_PID).write_text(json.dumps(info), encoding="utf-8")
        limite = time.monotonic() + 5
        while time.monotonic() < limite:
            if all(_leer_filas(Path(s), 1) for s in stats):
                return info
            if not all(_vivo(p) for p in pids):
                break
            time.sleep(0.2)
        self.parar(d)
        raise RuntimeError(f"algún proceso generador no arrancó o no dio señales de vida en 5 s; "
                           f"retirado (ver {d / FICHERO_LOG})")

    def presencia(self, d: Path, ventana_s: int = 10, cuenta_sin_destino: bool = False) -> dict:
        """Lo que el generador está enviando: suma de todos sus procesos en los últimos
        `ventana_s` segundos. Con `cuenta_sin_destino`, los envíos que no salen porque el nombre
        no resuelve también cuentan como presencia (solo la demanda de fondo, ver DemandaDeFondo)."""
        info = self._pid_info(d) or {}
        pids = info.get("pids", [])
        vivos = [p for p in pids if _vivo(p)]
        leidas = [_leer_filas(Path(s), ventana_s) for s in info.get("stats", [])]
        edades = [_edad_s(fs[-1]) for fs in leidas if fs]
        # Solo cuentan las filas DE la ventana: si el generador ya paró, sus últimas filas
        # escritas no son «lo que está enviando ahora».
        por_proceso = [[f for f in fs if _edad_s(f) <= ventana_s + 1] for fs in leidas]
        filas = [f for fs in por_proceso for f in fs]
        segundos = max((len(fs) for fs in por_proceso), default=0) or 1
        intentos = sum(f["intentos"] for f in filas)
        # Desde el 07-12-2026 (decisión del autor) también cuentan las conexiones FALLIDAS: si el
        # target está caído (sin endpoints, reiniciando), el generador sigue vivo e intentándolo y
        # la demanda sigue presente (s14: la liveness reinició el target y la demanda de fondo
        # salía «ausente» con 0 intentos y solo conexiones fallidas). Un nombre que no resuelve
        # (`sin_destino`) sigue sin contar (decidido el 04-12-2026), salvo con `cuenta_sin_destino`.
        fallidas = sum(f["conn_error"] for f in filas)
        sin_destino = sum(f.get("sin_destino", 0) for f in filas)
        presente = (bool(pids) and len(vivos) == len(pids) and len(edades) == len(pids)
                    and max(edades) < 5
                    and intentos + fallidas + (sin_destino if cuenta_sin_destino else 0) > 0)
        return {
            "presente": presente,
            "pids": pids, "pids_vivos": vivos,
            "edad_latido_mas_viejo_s": round(max(edades), 1) if edades else None,
            "tasa_objetivo": info.get("params", {}).get("tasa_rps"),
            "source_id": info.get("params", {}).get("source_id", "fijo"),
            "sesiones_por_s": round(sum(f.get("sesiones", 0) for f in filas) / segundos, 1),
            "intentos_por_s": round(intentos / segundos, 1),
            "conexiones_fallidas_por_s": round(fallidas / segundos, 1),
            "ok_por_s": round(sum(f["ok"] for f in filas) / segundos, 1),
            "timeouts": sum(f["timeouts"] for f in filas),
            "errores": sum(f["http_error"] + f["conn_error"] for f in filas),
            "sin_destino": sin_destino,
            "dns_errores": sum(f.get("dns_errores", 0) for f in filas),
            "destinos": sorted({f.get("destino") for f in filas if f.get("destino")}),
            "lat_p95_ms_max": max((f["lat_p95_ms"] for f in filas if f["lat_p95_ms"]), default=None),
            "cpu_proceso_pct_max": max((f["cpu_proceso_pct"] for f in filas), default=None),
        }

    def parar(self, d: Path) -> list[int]:
        """SIGTERM a cada proceso (y a su grupo), SIGKILL si no sale en 5 s. Devuelve los PIDs."""
        info = self._pid_info(d) or {}
        pids = set(self.procesos_con_marca()) | {p for p in info.get("pids", []) if _vivo(p)}
        for pid in pids:
            try:
                os.killpg(os.getpgid(pid), signal.SIGTERM)
            except (ProcessLookupError, PermissionError):
                pass
        limite = time.monotonic() + 5
        while time.monotonic() < limite and any(_vivo(p) for p in pids):
            time.sleep(0.2)
        for pid in pids:
            if _vivo(pid):
                try:
                    os.kill(pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
        return sorted(pids)

    def ausencia(self, d: Path) -> dict:
        """Retirada mecánica: no queda ningún proceso y ningún fichero de latidos sigue creciendo."""
        info = self._pid_info(d) or {}
        restos = self.procesos_con_marca()
        vivos = [p for p in info.get("pids", []) if _vivo(p)]
        ultimas = [fs[-1] for s in info.get("stats", []) if (fs := _leer_filas(Path(s), 1))]
        edad_min = min((_edad_s(f) for f in ultimas), default=None)
        return {
            "ok": not restos and not vivos and (edad_min is None or edad_min > 3),
            "procesos_con_marca": restos, "pids_vivos": vivos,
            "edad_latido_mas_reciente_s": round(edad_min, 1) if edad_min is not None else None,
        }

    def esperar_ausencia(self, d: Path, max_s: float = 5) -> dict:
        """Justo después de parar, el último latido tiene décimas de segundo: se espera a que los
        ficheros dejen de crecer. Medido el 01-12-2026: sin esta espera, una retirada correcta
        salía como no verificada (latido de 0,3 s, cero procesos vivos)."""
        limite = time.monotonic() + max_s
        a = self.ausencia(d)
        while not a["ok"] and time.monotonic() < limite:
            time.sleep(0.5)
            a = self.ausencia(d)
        return a

    # ---- lo que usa cada avería
    def inyectar_hacia_el_target(self, params: dict, run_id: str, d: Path) -> dict:
        """Resuelve el nombre del target en Lighthouse y lanza el generador hacia él."""
        dns_ip = ip_lighthouse()
        ips = resolver_a(NOMBRE_CLUSTERSET, dns_ip)
        if not ips:
            raise RuntimeError(f"Lighthouse ({dns_ip}) no resuelve {NOMBRE_CLUSTERSET}: {ips!r}")
        info = self.lanzar(PUERTO, params, run_id, d, ips=ips,
                           dns=(NOMBRE_CLUSTERSET, dns_ip, 53))
        return {"destino": f"{NOMBRE_CLUSTERSET} → {','.join(ips)}:{PUERTO}{RUTA}",
                "dns_lighthouse": dns_ip, "pids": info["pids"]}


# ============================================================
# Demanda de fondo (condición previa de las averías 10, 12, 13 y 14; 07-12-2026)
# ============================================================
#
# Decisión 1 del autor (07-12-2026): con el tráfico normal (dos clients, 1 petición cada 5 s) el
# target usa ~6–10m de CPU y quitarle CPU no se nota. Las averías de CPU 10, 12, 13 y 14 llevan
# antes de la guardia una demanda MODERADA con este mismo generador (misma ruta, mismo payload,
# sigue al servicio). El prompt de las herramientas la describe como tráfico de usuarios que entra
# por management, variable, desde nada hasta ~150 peticiones/s (decisión 2), así que la base no
# la ve como anomalía.
#   · Marca propia y COMÚN a las cuatro averías: el `revert()` de cualquiera de ellas para los
#     restos de otra (higiene).
#   · Carpeta de estado propia y FIJA (`~/.cache/p3/fondo`, ver `DemandaDeFondo`): sus ficheros
#     de PIDs y latidos no se mezclan con los del generador de otra avería.
#   · TASA: 100/s desde el 10-12-2026 (decisión del autor tras M1; antes, 120/s provisional). M1
#     (10-12-2026, target 0.4.0): estrangulado el 11 % de los periodos a 100/s, el 52 % a 120/s
#     y el 85 % a 150/s. Una réplica de 320m sirve ~310/s.
#   · `t_max_s` = 1800 s: cubre condición previa + portón (≥ 3 min) + pregunta «base» (≤ 5 min)
#     + avería (≥ 5 min, más lo que tarden las herramientas).

MARCA_FONDO = "p3-demanda-fondo"
DIR_FONDO = Path.home() / ".cache" / "p3" / "fondo"
T_MAX_FONDO_S = 1800
PARAMS_FONDO = {**PARAMS_GENERADOR, "tasa_rps": 100, "procesos": 1, "concurrencia": 32,
                "t_max_s": T_MAX_FONDO_S}


class DemandaDeFondo:
    """La demanda de fondo. Su carpeta de estado es FIJA (`DIR_FONDO`): el motor llama a
    `preparar(params)` SIN carpeta y a `verificar_activa()`/`revert()` CON la del run; con una
    carpeta fija todas las llamadas encuentran los mismos PIDs y latidos. `copiar_registro()` deja
    una copia de los latidos en la carpeta del run (la llama el `revert()` de cada avería)."""

    def __init__(self, marca: str = MARCA_FONDO, d: Path = DIR_FONDO):
        self.gen = Generador(marca)
        self.dir = Path(d)

    def _d(self) -> Path:
        self.dir.mkdir(parents=True, exist_ok=True)
        return self.dir

    def lanzar(self, run_id: str, params: dict | None = None) -> dict:
        p = {**PARAMS_FONDO, **(params or {})}
        return {"params": p, **self.gen.inyectar_hacia_el_target(p, run_id, self._d())}

    def presencia(self) -> dict:
        """Decisión del autor (07-12-2026): en la demanda de fondo, «sin destino» también cuenta
        como presente. Es la condición previa, no la avería: el generador sigue vivo e
        intentándolo, y si el nombre no resuelve es porque el target no tiene réplica lista (s14:
        tras cada reinicio por la liveness, Lighthouse retira el registro DNS ~27 s, medido).
        El generador de s2–s9 (la avería misma) mantiene la regla del 04-12-2026."""
        return self.gen.presencia(self._d(), cuenta_sin_destino=True)

    def parar(self) -> list[int]:
        return self.gen.parar(self._d())

    def esperar_ausencia(self) -> dict:
        return self.gen.esperar_ausencia(self._d())

    def copiar_registro(self, destino) -> list[str]:
        """Copia el fichero de PIDs y los latidos de la última demanda de fondo a
        `destino/fondo/`. Nunca lanza excepción."""
        import shutil
        try:
            info = self.gen._pid_info(self._d()) or {}
            fuentes = [self._d() / FICHERO_PID, *map(Path, info.get("stats", []))]
            dst = Path(destino) / "fondo"
            if dst.resolve() == self._d().resolve():
                return []
            dst.mkdir(parents=True, exist_ok=True)
            copiados = []
            for f in fuentes:
                if f.exists():
                    shutil.copy2(f, dst / f.name)
                    copiados.append(f.name)
            return copiados
        except Exception as e:
            return [f"error: {e!r}"]


FONDO = DemandaDeFondo()


# ============================================================
# Pruebas manuales comunes
# ============================================================

def vigilar(verificar_activa, d: Path, duracion_s: int, cada_s: int = 15, t0=None) -> list:
    """Imprime cada `cada_s` la presencia del generador y el efecto en el target."""
    t0 = t0 or time.monotonic()
    filas = []
    while time.monotonic() - t0 < duracion_s:
        time.sleep(cada_s)
        v = verificar_activa(d)
        ev = v["evidencia"]
        g = ev.get("generador", {})
        t = ev.get("target_registro", {})
        fila = {"t_s": int(time.monotonic() - t0), "activa": v["ok"], **{
            k: g.get(k) for k in ("presente", "intentos_por_s", "ok_por_s", "timeouts",
                                  "lat_p95_ms_max", "cpu_proceso_pct_max", "destinos",
                                  "sesiones_por_s")},
                **{f"target_{k}": t.get(k) for k in ("cpu_ratio", "latencia_sonda_ms",
                                                     "exito_sonda_pct", "listos", "pods",
                                                     "pendientes", "reinicios")},
                **{f"target_{k}": t.get(k) for k in ("cpu_nodo_fog_pct", "cpu_fog_suma_modos",
                                                     "throttling_pct", *CLAVES_RAM, "mem_batch_mi", "cpu_batch_cores")
                   if k in t}}
        for k, val in ev.items():
            if k not in ("generador", "target_registro"):
                fila[k] = val
        filas.append(fila)
        print(json.dumps(fila, ensure_ascii=False), flush=True)
    return filas


def medir_fondo(tasas: list[int], paso_s: int, base_s: int = 60, cada_s: int = 15) -> list:
    """Medición M1 (TOCA EL TESTBED): `base_s` sin demanda y luego la demanda de fondo a cada tasa
    durante `paso_s`, leyendo el efecto en el target cada `cada_s`. Para SIEMPRE al terminar."""
    filas = []
    t0 = time.monotonic()

    def leer(fase):
        fila = {"t_s": int(time.monotonic() - t0), "fase": fase, **efecto_cpu()}
        if fase != "base":
            fila["fondo"] = {k: v for k, v in FONDO.presencia().items()
                             if k in ("presente", "intentos_por_s", "ok_por_s", "timeouts",
                                      "errores", "lat_p95_ms_max")}
        filas.append(fila)
        print(json.dumps(fila, ensure_ascii=False), flush=True)
    try:
        while time.monotonic() - t0 < base_s:
            time.sleep(cada_s)
            leer("base")
        for tasa in tasas:
            FONDO.lanzar(f"medir-fondo-{tasa}", {"tasa_rps": tasa, "t_max_s": paso_s + 60})
            t1 = time.monotonic()
            try:
                while time.monotonic() - t1 < paso_s:
                    time.sleep(cada_s)
                    leer(f"{tasa}/s")
            finally:
                FONDO.parar()
    finally:
        FONDO.parar()
        print(json.dumps({"fondo_retirado": FONDO.esperar_ausencia()}), flush=True)
    return filas


def _main_generador(argv=None) -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="modo", required=True)
    g = sub.add_parser("_generador")
    for a in ("--marca", "--ips", "--params", "--stats"):
        g.add_argument(a, required=True)
    g.add_argument("--puerto", type=int, required=True)
    g.add_argument("--nombre", default=None)
    g.add_argument("--dns", default=None)
    g.add_argument("--dns-puerto", type=int, default=53)
    m = sub.add_parser("medir-fondo", help="M1: demanda de fondo a varias tasas (TOCA EL TESTBED)")
    m.add_argument("--tasas", default="100,150")
    m.add_argument("--paso", type=int, default=240)
    m.add_argument("--base", type=int, default=60)
    args = ap.parse_args(argv)
    if args.modo == "medir-fondo":
        medir_fondo([int(x) for x in args.tasas.split(",")], args.paso, args.base)
        return 0
    return _proceso_generador(args)


if __name__ == "__main__":
    sys.exit(_main_generador())
