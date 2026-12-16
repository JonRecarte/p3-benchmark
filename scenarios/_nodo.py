#!/usr/bin/env python3
"""
Pieza COMÚN: órdenes en los nodos del testbed por SSH (07-12-2026, avería 12).

Un proceso ajeno a Kubernetes tiene que correr EN el nodo, no en un pod: la vía es SSH directo,
como en P0 (`evaluation/common.py`, `ssh_node`).

CREDENCIALES
  No se copian a este repositorio (está en GitHub). Se leen en tiempo de ejecución del diccionario
  `NODE_SSH` del `evaluation/common.py` de P0 (el repositorio que contiene a p3-benchmark),
  interpretando el fichero con `ast`, sin importarlo ni ejecutarlo. Alternativa: la variable de
  entorno `P3_NODOS_SSH` con la ruta de un JSON `{"fog": ["usuario@ip", "contraseña"], …}`.
  La contraseña va a `sshpass` por la variable de entorno `SSHPASS` (`sshpass -e`), no en la línea
  de órdenes: no sale en `ps` de management. Nunca se imprime ni se guarda en los registros.

Un timeout no lanza excepción: se devuelve como resultado fallido (código 124), como `kubectl`.

LECTURAS CON REINTENTOS (`leer()`, 09-12-2026): con el nodo bajo presión (thrashing de swap en
s18, noche del 08→09-12) el SSH puede tardar más que su timeout. Un fallo de LECTURA no es una
avería ausente: se reintenta, como `_batch.estado_job()`. Solo para órdenes sin efectos: lanzar o
matar un proceso va siempre por `ssh()`, con un solo intento.

ÓRDENES COMO ROOT (`sudo()`, 09-12-2026, averías 38 y 39): `sudo -S -p ''` con la contraseña por la
ENTRADA ESTÁNDAR (nunca en la línea de órdenes ni en la salida), como `vaciar_swap.py`. El script
viaja en base64 en la línea de órdenes (no lleva secretos): así no hay que pelear con las comillas.
Un solo intento, como `ssh()`.

PROCESOS DE UN CONTENEDOR (`procesos_contenedor()`, 09-12-2026): los PIDs en el nodo de los procesos
cuyo cgroup lleva el ID del contenedor (`/proc/*/cgroup`, legible sin sudo), con su estado
(`/proc/PID/stat`: R, S, T = parado…) y su PID dentro del contenedor (`NSpid`; 1 = el principal).
Solo lectura: va por `leer()`, con reintentos.
"""

import ast
import base64
import json
import re
import os
import subprocess
import time
from functools import lru_cache
from pathlib import Path

COMMON_P0 = Path(__file__).resolve().parents[2] / "evaluation" / "common.py"

LECTURA_INTENTOS = 3      # leer(): mismo criterio que _batch.LECTURA_INTENTOS
LECTURA_PAUSA_S = 2


@lru_cache(maxsize=1)
def _credenciales() -> dict:
    alt = os.environ.get("P3_NODOS_SSH")
    if alt:
        return {k: tuple(v) for k, v in json.loads(Path(alt).read_text(encoding="utf-8")).items()}
    arbol = ast.parse(COMMON_P0.read_text(encoding="utf-8"))
    for nodo in arbol.body:
        if isinstance(nodo, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "NODE_SSH"
                                                for t in nodo.targets):
            return {k: tuple(v) for k, v in ast.literal_eval(nodo.value).items()}
    raise RuntimeError(f"no se encontró NODE_SSH en {COMMON_P0}")


def host(nodo: str) -> str:
    return _credenciales()[nodo][0]


def ssh(nodo: str, orden: str, timeout: int = 30) -> subprocess.CompletedProcess:
    """Ejecuta `orden` (una línea de shell) en el nodo, sin sudo."""
    destino, clave = _credenciales()[nodo]
    cmd = ["sshpass", "-e", "ssh", "-o", "StrictHostKeyChecking=no", "-o", "ConnectTimeout=8",
           destino, orden]
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                              env={**os.environ, "SSHPASS": clave}, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(cmd[:3] + [destino, orden], 124, stdout="",
                                           stderr=f"ssh timeout ({timeout}s): nodo {nodo} no responde")


def leer(nodo: str, orden: str, timeout: int = 30, codigos_ok: tuple = (0,),
         intentos: int = LECTURA_INTENTOS) -> tuple[subprocess.CompletedProcess, int]:
    """`ssh()` de SOLO LECTURA con reintentos: repite si el código no está en `codigos_ok` (SSH
    caído = 255, timeout = 124). Devuelve el último resultado y los intentos usados. Nunca para
    órdenes con efectos: repetir un lanzamiento podría dejar dos procesos."""
    r = None
    for intento in range(1, intentos + 1):
        if intento > 1:
            time.sleep(LECTURA_PAUSA_S)
        r = ssh(nodo, orden, timeout=timeout)
        if r.returncode in codigos_ok:
            return r, intento
    return r, intentos


def sudo(nodo: str, script: str, timeout: int = 30) -> subprocess.CompletedProcess:
    """Ejecuta `script` (sh) COMO ROOT en el nodo. Un solo intento: puede tener efectos."""
    destino, clave = _credenciales()[nodo]
    b64 = base64.b64encode(script.encode()).decode()
    orden = f"sudo -S -p '' sh -c \"$(echo {b64} | base64 -d)\""
    cmd = ["sshpass", "-e", "ssh", "-o", "StrictHostKeyChecking=no", "-o", "ConnectTimeout=8",
           destino, orden]
    try:
        return subprocess.run(cmd, input=clave + "\n", capture_output=True, text=True,
                              timeout=timeout, env={**os.environ, "SSHPASS": clave})
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(cmd[:3] + [destino, orden], 124, stdout="",
                                           stderr=f"ssh timeout ({timeout}s): nodo {nodo} no responde")


def id_contenedor(cid: str) -> str:
    """`containerd://<hex>` → `<hex>`; rechaza cualquier otra cosa (va a una orden de shell)."""
    h = (cid or "").split("://", 1)[-1]
    if not re.fullmatch(r"[0-9a-f]{12,64}", h):
        raise ValueError(f"ID de contenedor no válido: {cid!r}")
    return h


def _script_procesos(cid: str) -> str:
    return (f"for f in $(grep -l {cid} /proc/[0-9]*/cgroup 2>/dev/null); do "
            "p=${f#/proc/}; p=${p%/cgroup}; "
            "st=$(sed 's/.*) //' /proc/$p/stat 2>/dev/null | cut -d' ' -f1); "
            "ns=$(awk '/^NSpid/{print $NF}' /proc/$p/status 2>/dev/null); "
            '[ -n "$st" ] && echo "$p $st $ns"; done; true')


def procesos_contenedor(nodo: str, contenedor: str, timeout: int = 30) -> dict:
    """Procesos del contenedor en el nodo: `{"ok", "procesos": [{"pid", "estado", "pid_ns"}],
    "intentos"}`; `ok` False si no se pudo leer (no lanza)."""
    try:
        cid = id_contenedor(contenedor)
    except ValueError as e:
        return {"ok": False, "error": str(e), "procesos": [], "intentos": 0}
    r, n = leer(nodo, _script_procesos(cid), timeout=timeout)
    if r.returncode != 0:
        return {"ok": False, "error": (r.stderr or "").strip()[:200], "procesos": [], "intentos": n}
    procs = []
    for linea in r.stdout.splitlines():
        x = linea.split()
        if len(x) >= 2 and x[0].isdigit():
            procs.append({"pid": int(x[0]), "estado": x[1],
                          "pid_ns": int(x[2]) if len(x) > 2 and x[2].isdigit() else None})
    return {"ok": True, "procesos": procs, "intentos": n}
