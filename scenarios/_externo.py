#!/usr/bin/env python3
"""
Servicio externo del que depende el target 0.5.x: el REGISTRO DE FUENTES (averías 40 y 41).

Diseño decidido por el autor el 10-12-2026 (CLAUDE.md §7.1, averías 40–42):
  · El target 0.5.x valida el `source_id` de cada `POST /data` contra el registro de fuentes
    (`SOURCE_REGISTRY_URL`), con 20 s de caché por fuente y fallo cerrado (503).
  · El registro es un servicio «de otro equipo», FUERA DEL ÁMBITO DEL ORQUESTADOR: un contenedor
    Docker en el host de management (`CONTENEDOR`, red del host, `PUERTO`), no un objeto de
    Kubernetes. Las herramientas evaluadas no tienen ningún mando sobre él.
  · «Cae» = se CUELGA: `docker pause` (el congelador del cgroup) para el proceso; el núcleo sigue
    aceptando conexiones en el puerto, pero nadie contesta. El target agota su plazo (2 s) y
    responde 503: latencia y caída de la QoS.
  · Avería 41 (transitoria): además, un proceso DESACOPLADO en management (sesión propia, marca
    `MARCA_REANUDADOR` en su línea de órdenes) hace `docker unpause` a los `duracion_s`: la avería
    se retira sola aunque el motor muera.

Solo lee, salvo `pausar()`, `reanudar()`, `programar_reanudacion()`, `cancelar_reanudacion()` y
`arrancar()`. Todo corre en management (docker sin sudo); nunca lanza salvo `arrancar()`.
"""

import json
import os
import signal
import subprocess
import time
import urllib.error
import urllib.request

import _control as ctl
import _demanda as dem
import testbed

CONTENEDOR = "source-registry"
IMAGEN = f"{testbed.REGISTRO_IMAGENES}/source-registry:1.0.0"
PUERTO = 8099
URL = testbed.URL_REGISTRO_FUENTES               # SOURCE_REGISTRY_URL del target canónico
MARCA_REANUDADOR = "p3-reanudar-registro"
# Línea de órdenes EXACTA del reanudador (anclada): `pgrep -f` con solo la marca encontraría
# también cualquier otro proceso que la nombre (una shell que la busca, un editor…).
_ORDEN_REANUDADOR = "sleep {d:g}; docker unpause " + CONTENEDOR + " >/dev/null 2>&1"
PATRON_REANUDADOR = (r"^sh -c sleep [0-9.e+]+; docker unpause " + CONTENEDOR
                     + r" >/dev/null 2>&1 " + MARCA_REANUDADOR + "$")
T_DOCKER_S = 30


def _docker(*args: str, timeout: int = T_DOCKER_S) -> subprocess.CompletedProcess:
    cmd = ["docker", *args]
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(cmd, 124, "", f"docker timeout ({timeout}s)")
    except OSError as e:
        return subprocess.CompletedProcess(cmd, 127, "", repr(e))


# ============================================================
# Lecturas
# ============================================================

def estado() -> dict:
    """Estado del contenedor: `existe`, `estado` (running, paused, exited…), `pausado`,
    `corriendo`, `imagen`, `politica` (reinicio). `error` si docker no contesta."""
    r = _docker("inspect", CONTENEDOR)
    if r.returncode != 0:
        no_existe = "No such" in (r.stderr or "") or "no such" in (r.stderr or "")
        return {"existe": False if no_existe else None, "estado": None, "pausado": None,
                "corriendo": None, **({} if no_existe else {"error": (r.stderr or "").strip()[:200]})}
    try:
        info = json.loads(r.stdout)[0]
    except (ValueError, IndexError):
        return {"existe": None, "estado": None, "pausado": None, "corriendo": None,
                "error": "salida de docker inspect ilegible"}
    st = info.get("State", {})
    return {"existe": True, "estado": st.get("Status"), "pausado": bool(st.get("Paused")),
            "corriendo": bool(st.get("Running")), "imagen": info.get("Config", {}).get("Image"),
            "politica": info.get("HostConfig", {}).get("RestartPolicy", {}).get("Name"),
            "inicio": st.get("StartedAt")}


def responde(timeout: float = 2.0) -> dict:
    """GET /health desde management, como lo vería un consumidor."""
    t0 = time.monotonic()
    try:
        with urllib.request.urlopen(f"{URL}/health", timeout=timeout) as r:
            ok = r.status == 200
        return {"ok": ok, "ms": round((time.monotonic() - t0) * 1000, 1)}
    except (urllib.error.URLError, OSError, TimeoutError) as e:
        return {"ok": False, "ms": round((time.monotonic() - t0) * 1000, 1),
                "error": repr(getattr(e, "reason", e))[:160]}


def reanudadores() -> list[int]:
    """PIDs de los procesos de reanudación pendientes (avería 41)."""
    r = subprocess.run(["pgrep", "-f", PATRON_REANUDADOR], capture_output=True, text=True)
    return sorted(int(x) for x in r.stdout.split() if x.strip().isdigit() and int(x) != os.getpid())


def en_canonico(e: dict | None = None, r: dict | None = None) -> dict:
    """Canónico = el contenedor corre, sin pausa, contesta a /health y no hay reanudación
    pendiente."""
    e = e if e is not None else estado()
    r = r if r is not None else responde()
    pend = reanudadores()
    return {"ok": bool(e.get("corriendo")) and e.get("pausado") is False and r["ok"] and not pend,
            "contenedor": e, "responde": r, "reanudadores": pend}


def efecto_en_target() -> dict:
    """Lo que ve el target de su dependencia (`/admin/sources` de cada réplica)."""
    out = []
    for x in ctl.target_sources():
        out.append({k: x.get(k) for k in ("pod", "listo", "registry", "cached", "inflight",
                                          "lookups", "failures", "last_error", "last_ok_age_s",
                                          "error") if k in x})
    return {"replicas": out}


# ============================================================
# Cambios (TOCAN EL TESTBED: el host de management)
# ============================================================

def pausar() -> dict:
    r = _docker("pause", CONTENEDOR)
    return {"t": dem.ahora_iso(), "codigo": r.returncode, "salida": ((r.stdout or r.stderr) or "").strip()[:200]}


def reanudar() -> dict:
    """`docker unpause` si está en pausa. Idempotente."""
    e = estado()
    if not e.get("pausado"):
        return {"t": dem.ahora_iso(), "codigo": 0, "salida": "no estaba en pausa", "estado": e}
    r = _docker("unpause", CONTENEDOR)
    return {"t": dem.ahora_iso(), "codigo": r.returncode, "salida": ((r.stdout or r.stderr) or "").strip()[:200]}


def programar_reanudacion(duracion_s: float) -> dict:
    """Deja en management un proceso desacoplado (sesión propia) que hace `docker unpause` a los
    `duracion_s`: sobrevive al motor."""
    script = _ORDEN_REANUDADOR.format(d=float(duracion_s))
    p = subprocess.Popen(["sh", "-c", script, MARCA_REANUDADOR], stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         start_new_session=True, close_fds=True)
    return {"t": dem.ahora_iso(), "pid": p.pid, "duracion_s": float(duracion_s)}


def cancelar_reanudacion() -> list[int]:
    """Termina los procesos de reanudación pendientes (y su `sleep`, en el mismo grupo)."""
    pids = reanudadores()
    for pid in pids:
        for f in (lambda: os.killpg(pid, signal.SIGTERM), lambda: os.kill(pid, signal.SIGTERM)):
            try:
                f()
                break
            except (ProcessLookupError, PermissionError):
                continue
    return pids


def arrancar() -> dict:
    """Montaje permanente (no lo usa ninguna avería): arranca el registro si no existe o está
    parado. Política de reinicio `unless-stopped` (vuelve solo tras reiniciar management)."""
    e = estado()
    if e.get("corriendo"):
        return {"cambio": False, "estado": e}
    if e.get("existe"):
        r = _docker("start", CONTENEDOR)
    else:
        r = _docker("run", "-d", "--name", CONTENEDOR, "--network", "host",
                    "--restart", "unless-stopped", "-e", f"PORT={PUERTO}", IMAGEN, timeout=120)
    if r.returncode != 0:
        raise RuntimeError(f"no se pudo arrancar {CONTENEDOR}: {(r.stderr or '').strip()[:300]}")
    return {"cambio": True, "estado": estado()}


if __name__ == "__main__":
    import sys
    if len(sys.argv) > 1 and sys.argv[1] == "arrancar":
        print(json.dumps(arrancar(), indent=2, default=str))
    else:
        print(json.dumps({"canonico": en_canonico(), "target": efecto_en_target()},
                         indent=2, default=str))
