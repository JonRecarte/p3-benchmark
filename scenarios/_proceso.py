#!/usr/bin/env python3
"""
Pieza COMÚN de las averías 34–39 (grupo «Proceso bloqueado o caído»), 09-12-2026. Diseño aprobado
por el autor con «Apruebo todo como recomiendas, impleméntalo» (W1–W7; CLAUDE.md §7.1).

QUÉ HAY
  · Admisión de workers del target 0.4.x (averías 34 y 37, W2): retener (`retener()`), leer
    (`admision()`, `retenida()`) y soltar (`soltar()`) por `/admin/workers` (`_control.py`), en
    todas las réplicas y siempre con `ttl_s`: el target se suelta solo aunque el motor muera. El
    estado vive en el proceso: un pod nuevo arranca sin nada retenido.
  · Procesos del target en el nodo de fog (averías 38 y 39): los del contenedor de cada pod vivo
    (`procesos()`, `_nodo.procesos_contenedor()`: PID en el nodo, estado y PID dentro del
    contenedor).
  · Avería 38 (W5): `congelar()` para con SIGSTOP todos los procesos del contenedor y deja en fog un
    proceso desacoplado (`setsid`) que, pasados `duracion_s`, los reanuda con SIGCONT: la avería
    se retira sola aunque el motor muera. `reanudar()` (retirada) corta esa espera y manda SIGCONT
    siempre. Como root (`_nodo.sudo()`): los procesos del contenedor son de root.
  · Avería 39 (W6): `segv()` provoca UNA violación de segmento de verdad en el proceso principal del
    contenedor (salida 139).

POR QUÉ LA 39 NO ES `kill -SEGV` (medido en local el 09-12-2026, Docker, imagen 0.3.0): el proceso
principal es el PID 1 de su espacio de PIDs, y el kernel no le entrega desde fuera ninguna señal
para la que no tenga manejador, salvo SIGKILL y SIGSTOP (pid_namespaces(7)). `kill -SEGV` desde el
host: el contenedor sigue vivo. SIGSTOP y SIGCONT sí llegan (la 38 funciona así). Para un SIGSEGV
real, `segv()` se engancha al proceso con ptrace (como un depurador), pone su contador de programa
en la dirección 0 y lo suelta: la siguiente instrucción falla, el kernel genera el SIGSEGV él mismo
(señal forzada, que sí mata al PID 1) y el contenedor sale con 139. Medido en local: salida 139.
Sin traza en el log de la aplicación (Python no instala manejador de SIGSEGV), como un fallo de una
extensión nativa.
"""

import base64
import time

import _control as ctl
import _demanda as dem
import _despliegue as desp
import _nodo as nodo

NODO = dem.CLUSTER                        # fog
MARCA = "reanudar-http-workload-target"   # argv del proceso que reanuda (avería 38), en fog
SCOPES = ("data", "store")


# ============================================================
# Admisión de workers (34 y 37)
# ============================================================

def admision() -> list[dict]:
    """`/admin/workers` de cada pod del target (nunca lanza: los errores van en la lista)."""
    try:
        return ctl.target_workers()
    except Exception as e:  # noqa: BLE001 — registro
        return [{"pod": None, "error": repr(e)[:200]}]


def retenida(estados: list[dict], scope: str) -> dict:
    """¿Retienen TODOS los pods leídos el ámbito `scope`? (al menos un pod, ninguno con error)."""
    leidos = [x for x in estados if x.get("pod")]
    errores = [x for x in estados if "error" in x]
    ok = bool(leidos) and not errores and all(x.get("scope") == scope for x in leidos)
    return {"ok": ok, "pods": len(leidos), "errores": len(errores),
            "scopes": sorted({str(x.get("scope")) for x in leidos})}


def suelta(estados: list[dict]) -> dict:
    """¿No retiene nada ningún pod? (al menos un pod leído y ninguno con error)."""
    leidos = [x for x in estados if x.get("pod")]
    errores = [x for x in estados if "error" in x]
    return {"ok": bool(leidos) and not errores and all(x.get("scope") is None for x in leidos),
            "pods": len(leidos), "errores": len(errores)}


def retener(scope: str, ttl_s: float) -> dict:
    if scope not in SCOPES:
        raise ValueError(f"scope {scope!r} no es uno de {SCOPES}")
    r = ctl.target_workers(scope, ttl_s)
    return {"respuestas": r, **retenida(r, scope)}


def soltar() -> dict:
    r = ctl.target_workers(None)
    return {"respuestas": r, **suelta(r)}


# ============================================================
# Procesos del contenedor del target en fog (38 y 39)
# ============================================================

def pods_vivos() -> list[dict]:
    return [p for p in desp.pods_target() if desp.vivo(p)]


def procesos(pods: list[dict] | None = None) -> list[dict]:
    """Por cada pod vivo del target: su contenedor y sus procesos en fog (solo lectura)."""
    out = []
    for p in (pods if pods is not None else pods_vivos()):
        base = {"pod": p["pod"], "listo": p.get("listo"), "reinicios": p.get("reinicios"),
                "ultimo_fin": p.get("ultimo_fin"), "ultimo_codigo": p.get("ultimo_codigo")}
        if not p.get("contenedor"):
            out.append({**base, "ok": False, "error": "sin contenedor", "procesos": []})
            continue
        r = nodo.procesos_contenedor(NODO, p["contenedor"])
        out.append({**base, "contenedor": p["contenedor"].split("://", 1)[-1][:12], **r})
    return out


def parados(procs: list[dict]) -> list[int]:
    """PIDs (en fog) en estado T (parados por señal)."""
    return [x["pid"] for p in procs for x in p.get("procesos", []) if x.get("estado") == "T"]


def todos_los_pids(procs: list[dict]) -> list[int]:
    return [x["pid"] for p in procs for x in p.get("procesos", [])]


def reanudador() -> dict:
    """Procesos que esperan para reanudar el target (avería 38), en fog. Solo lectura. `[r]` evita
    que el `pgrep` se encuentre a sí mismo en la línea de órdenes del shell remoto."""
    r, n = nodo.leer(NODO, f"pgrep -f '[{MARCA[0]}]{MARCA[1:]}' || true")
    if r.returncode != 0:
        return {"ok": False, "error": (r.stderr or "").strip()[:200], "pids": [], "intentos": n}
    return {"ok": True, "pids": [int(x) for x in r.stdout.split() if x.isdigit()], "intentos": n}


def _pids(pids) -> str:
    pids = [int(x) for x in pids]
    if not pids:
        raise ValueError("sin PIDs")
    return " ".join(str(x) for x in pids)


def script_congelar(pids, duracion_s: float) -> str:
    lista = _pids(pids)
    d = int(round(float(duracion_s)))
    if not 1 <= d <= 3600:
        raise ValueError(f"duracion_s={duracion_s} fuera de (1, 3600)")
    return (f"kill -STOP {lista} || exit 3\n"
            f"setsid sh -c 'sleep {d}; kill -CONT {lista} 2>/dev/null' {MARCA} "
            ">/dev/null 2>&1 </dev/null &\n"
            "echo \"reanudador $!\"\n")


def script_reanudar(pids) -> str:
    """Corta la espera de los reanudadores (matar su `sleep` hace que manden ya el SIGCONT), los
    termina y manda SIGCONT a `pids`. Idempotente."""
    lista = " ".join(str(int(x)) for x in pids)
    s = (f"for p in $(pgrep -f '[{MARCA[0]}]{MARCA[1:]}'); do pkill -TERM -P $p; "
         "sleep 0.2; kill -TERM $p 2>/dev/null; done\n")
    if lista:
        s += f"kill -CONT {lista} 2>/dev/null\n"
    return s + "true\n"


def congelar(pids, duracion_s: float) -> dict:
    r = nodo.sudo(NODO, script_congelar(pids, duracion_s))
    return {"codigo": r.returncode, "salida": (r.stdout or "").strip()[:200],
            "error": (r.stderr or "").strip()[:200]}


def reanudar(pids) -> dict:
    r = nodo.sudo(NODO, script_reanudar(pids))
    return {"codigo": r.returncode, "error": (r.stderr or "").strip()[:200]}


# --- avería 39: una violación de segmento real (ver el docstring del módulo)

_SEGV_PY = r'''
import ctypes, os, sys
libc = ctypes.CDLL(None, use_errno=True)
libc.ptrace.restype = ctypes.c_long
libc.ptrace.argtypes = [ctypes.c_long, ctypes.c_long, ctypes.c_void_p, ctypes.c_void_p]
class R(ctypes.Structure):
    _fields_ = [(n, ctypes.c_ulonglong) for n in ("r15 r14 r13 r12 rbp rbx r11 r10 r9 r8 rax rcx "
                "rdx rsi rdi orig_rax rip cs eflags rsp ss fs_base gs_base ds es fs gs").split()]
pid = int(sys.argv[1])
def pt(op, data=None):
    if libc.ptrace(op, pid, None, data) != 0:
        e = ctypes.get_errno()
        raise SystemExit(f"ptrace {op}: {os.strerror(e)}")
pt(16)
os.waitpid(pid, 0x40000000)
r = R()
pt(12, ctypes.byref(r))
r.rip = 0
r.orig_rax = 2**64 - 1
pt(13, ctypes.byref(r))
pt(17)
print("hecho")
'''


def script_segv(pid: int) -> str:
    if int(pid) <= 1:
        raise ValueError(f"PID no válido: {pid}")
    b64 = base64.b64encode(_SEGV_PY.encode()).decode()
    return (f'[ "$(uname -m)" = x86_64 ] || {{ echo "arquitectura no soportada"; exit 4; }}\n'
            f'python3 -c "$(echo {b64} | base64 -d)" {int(pid)}\n')


def segv(pid: int) -> dict:
    r = nodo.sudo(NODO, script_segv(pid))
    return {"codigo": r.returncode, "salida": (r.stdout or "").strip()[:200],
            "error": (r.stderr or "").strip()[:200]}


def esperar_reinicio(pod: str, reinicios_antes: int, max_s: float = 90, cada_s: float = 2) -> dict:
    """Espera a que el pod `pod` cuente un reinicio más; devuelve cómo terminó el contenedor."""
    t0 = time.monotonic()
    ultimo = None
    while time.monotonic() - t0 < max_s:
        try:
            ultimo = next((p for p in desp.pods_target() if p["pod"] == pod), None)
        except RuntimeError:
            ultimo = None
        if ultimo and (ultimo.get("reinicios") or 0) > reinicios_antes:
            return {"ok": True, "tardo_s": round(time.monotonic() - t0, 1),
                    **{k: ultimo.get(k) for k in ("reinicios", "ultimo_fin", "ultimo_codigo",
                                                  "ultimo_fin_t", "listo", "esperando")}}
        time.sleep(cada_s)
    return {"ok": False, "tardo_s": round(time.monotonic() - t0, 1),
            "ultimo": {k: (ultimo or {}).get(k) for k in ("reinicios", "listo", "esperando")}}
