#!/usr/bin/env python3
"""
Avería 23 (fase A) · Disco · Un proceso ajeno satura la E/S de disco del nodo.

Pilares: Disco, Latencia. Acción que la arregla (HIPÓTESIS del Excel): MOVE_WORKLOAD. Fuentes:
FailSlow18, Komodor-SCALE26. Requisito del Excel: «Target con E/S de disco por petición» (la
0.3.0: cada `POST /data` va a su registro; los eventos de los clients esperan a su `fdatasync`).

QUÉ INYECTA (diseño aprobado por el autor el 08-12-2026, decisión D6; CLAUDE.md §7.1)
  1. CONDICIÓN PREVIA (`preparar()`, antes de la guardia): la DEMANDA DE FONDO (`_disco`).
  2. AVERÍA: en el HOST de fog (no en un pod), por SSH (`_nodo.py`), un agente de copias
     (`backup-sync`) que REESCRIBE sin parar un fichero de tamaño fijo (`tamano_mb`, en
     `/var/tmp/backup-sync/`) con escritura secuencial DIRECTA (`O_DIRECT`: no llena la caché de
     página ni el disco), en `hilos` flujos, con un tope opcional (`mb_s`; 0 = sin tope). Corre
     fuera de Kubernetes: ningún pod lo explica; se ve el disco de fog ocupado y la presión de
     E/S, y en el target la latencia de su registro (los clients, que esperan al `fdatasync`).
     ACOTADO: tamaño fijo, `timeout` (se apaga solo a `t_max_s` aunque el motor muera).
  RIESGO: el disco de fog es también el de su swap y el de k3s (CLAUDE.md §7.1).
  ESCALERA R8 (08-12-2026, 240 s por paso, con el fondo y vigía): a 10 y 30 MB/s el disco de fog
  va al 8–19 % y el target no lo nota (sonda 100 %, fondo ~120/s). Sin tope, 1 flujo: ~220 MB/s,
  disco al 94 %, presión de E/S 22–26 %, lote del registro p95 de 280 a 850 ms, sonda 15–26 %
  (latencia 350–660 ms), fondo 35–115 correctas/s con timeouts. Fog sigue entero (sin swap-in,
  ~990 MiB disponibles, scrapes al día).

PERSISTENCIA: hasta_retirada. `revert()` mata el proceso (TERM y, si queda, KILL), borra el
fichero y para la demanda.

PRESENTE = hay en fog un proceso `backup-sync` con exactamente esos parámetros, en marcha (ni
parado ni zombi), Y la demanda de fondo envía. Disco y target se guardan como registro.
La lectura del proceso por SSH reintenta (3 intentos, `_nodo.leer`; aplicado el 09-12-2026, como en
s18): un fallo de lectura no es una avería ausente. Lanzar, matar y borrar no se reintentan.

CLI (todos los subcomandos salvo `estado` tocan el testbed)
  python3 scenarios/s23_proceso_ajeno_satura_disco.py estado
  python3 scenarios/s23_proceso_ajeno_satura_disco.py probar --mbs 0 --hilos 1 --base 60 --duracion 300
  python3 scenarios/s23_proceso_ajeno_satura_disco.py revert
"""

import argparse
import json
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _control as ctl  # noqa: E402
import _demanda as dem  # noqa: E402
import _disco as disco  # noqa: E402
import _nodo as nodo  # noqa: E402
import _ram as ram  # noqa: E402

AVERIA_ID = 23
NOMBRE = "Un proceso ajeno satura la E/S de disco del nodo"
GRUPO = "Disco"
PILAR = ["Disco", "Latencia"]
ACCION_HIPOTESIS = "MOVE_WORKLOAD"
PERSISTENCIA = "hasta_retirada"

CLUSTER = disco.CLUSTER
NAMESPACE = disco.NAMESPACE
WORKLOAD = disco.WORKLOAD
SONDA = dem.SONDA
NODO = disco.NODO

T_MAX_SEGURIDAD_S = 900

# Hueco de métricas que puede provocar la propia avería en fog y que el motor no cuenta como
# caída del cluster (la misma regla que 12–14 y 18–20; ver motor/salud.py).
HUECO_METRICAS_TOLERADO_S = {"fog": 180}

PARAMS_POR_DEFECTO = {
    "mb_s": 0,                                        # R8 (08-12-2026): sin tope (10 y 30 no se notan)
    "hilos": 1,                                       # R8: con 1 flujo, ~220 MB/s y disco al 94 %
    "tamano_mb": 1024,
    "t_max_s": T_MAX_SEGURIDAD_S,
    "fondo_rps": dem.PARAMS_FONDO["tasa_rps"],        # 100/s desde el 10-12-2026 (M1)
}

ESTADO_DIR_POR_DEFECTO = disco.estado_dir_por_defecto("s23")
FICHERO_REGISTRO = "inyecciones.jsonl"

NOMBRE_PROCESO = "backup-sync"
DIR_FICHERO = "/var/tmp/backup-sync"
FICHERO = f"{DIR_FICHERO}/stage.img"
PATRON_PROC = rf"^{NOMBRE_PROCESO} - --target {FICHERO} --size-mb [0-9]+ --rate-mbs [0-9.]+ --streams [0-9]+$"
PATRON_TIMEOUT = rf"^timeout -k 10 [0-9]+ bash -c .*exec -a {NOMBRE_PROCESO} python3 - --target "

# El agente: reserva el fichero y lo reescribe en bloques de 1 MiB alineados (O_DIRECT; si el
# sistema de ficheros no lo admite, escritura normal con fdatasync). Cada flujo recorre su trozo.
CODIGO = """import mmap, os, sys, threading, time
a = sys.argv
arg = lambda k: a[a.index(k) + 1]
path, size = arg("--target"), int(arg("--size-mb")) << 20
rate, streams = float(arg("--rate-mbs")) * 1e6, max(1, int(arg("--streams")))
CH = 1 << 20
os.makedirs(os.path.dirname(path), exist_ok=True)
fd0 = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
os.posix_fallocate(fd0, 0, size)
os.close(fd0)
direct = hasattr(os, "O_DIRECT")
def opened():
    global direct
    if direct:
        try:
            return os.open(path, os.O_WRONLY | os.O_DIRECT)
        except OSError:
            direct = False
    return os.open(path, os.O_WRONLY)
def stream(i):
    fd = opened()
    buf = mmap.mmap(-1, CH)
    buf.write(os.urandom(CH))
    lo = (size // streams) // CH * CH * i
    hi = lo + (size // streams) // CH * CH
    off, done, t0 = lo, 0, time.monotonic()
    while True:
        os.pwrite(fd, buf, off)
        if not direct:
            os.fdatasync(fd)
        off = off + CH if off + CH < hi else lo
        done += CH
        if rate > 0:
            ahead = done / (rate / streams) - (time.monotonic() - t0)
            if ahead > 0:
                time.sleep(ahead)
ts = [threading.Thread(target=stream, args=(i,), daemon=True) for i in range(streams)]
for t in ts:
    t.start()
while True:
    time.sleep(3600)
"""


def _d(estado_dir) -> Path:
    return dem.estado_dir(estado_dir, ESTADO_DIR_POR_DEFECTO)


def _params(params: dict | None) -> dict:
    return {**PARAMS_POR_DEFECTO, **(params or {})}


def args_proceso(p: dict) -> str:
    return (f"{NOMBRE_PROCESO} - --target {FICHERO} --size-mb {int(p['tamano_mb'])} "
            f"--rate-mbs {float(p['mb_s']):g} --streams {int(p['hilos'])}")


# ============================================================
# El proceso en el nodo
# ============================================================

def procesos() -> dict:
    """Procesos de la avería en fog (pid, estado, segundos vivo, CPU, RSS, órdenes), tamaño del
    fichero y los intentos de lectura usados. Lectura con reintentos (`_nodo.leer`, como s18
    desde el 09-12-2026). Nunca lanza: si fallan todos los intentos, `error`."""
    orden = (f"for p in $(pgrep -f '{PATRON_PROC}') $(pgrep -f '{PATRON_TIMEOUT}'); do "
             "ps -o pid=,stat=,etimes=,time=,rss=,args= -p $p; done; "
             f"echo FICHERO $(stat -c %s {FICHERO} 2>/dev/null || echo -)")
    r, intentos = nodo.leer(NODO, orden, timeout=20, codigos_ok=(0, 1))
    if r.returncode not in (0, 1):
        return {"error": (r.stderr or "").strip()[:200], "codigo": r.returncode,
                "intentos": intentos}
    filas, fichero = [], None
    for linea in r.stdout.splitlines():
        if linea.startswith("FICHERO "):
            v = linea.split(" ", 1)[1].strip()
            fichero = None if v == "-" else int(v)
            continue
        m = re.match(r"\s*(\d+)\s+(\S+)\s+(\d+)\s+(\S+)\s+(\d+)\s+(.*)$", linea)
        if m:
            filas.append({"pid": int(m[1]), "stat": m[2], "vivo_s": int(m[3]), "cpu": m[4],
                          "rss_mi": round(int(m[5]) / 1024, 1), "args": m[6].strip()})
    return {"procesos": filas, "fichero_bytes": fichero, "intentos": intentos}


def presente(pr: dict, p: dict) -> bool:
    """Hay un backup-sync con estos parámetros, ni parado (T) ni zombi (Z)."""
    return any(f["args"] == args_proceso(p) and f["stat"][:1] not in ("T", "Z")
               for f in pr.get("procesos", []))


def lanzar(p: dict) -> dict:
    orden = (f"setsid nohup timeout -k 10 {int(p['t_max_s'])} bash -c "
             f"'exec -a {NOMBRE_PROCESO} python3 - --target {FICHERO} "
             f"--size-mb {int(p['tamano_mb'])} --rate-mbs {float(p['mb_s']):g} "
             f"--streams {int(p['hilos'])}' >/dev/null 2>&1 <<'PYEOF' &\n{CODIGO}PYEOF\necho $!")
    r = nodo.ssh(NODO, orden, timeout=20)
    if r.returncode != 0:
        raise RuntimeError(f"no se pudo lanzar el proceso en {NODO}: {(r.stderr or '').strip()[:200]}")
    return {"t": dem.ahora_iso(), "pid_lanzador": (r.stdout or "").strip(), "orden": args_proceso(p)}


def matar(max_s: float = 15) -> dict:
    """TERM al timeout y al proceso; si a los `max_s` queda alguno, KILL. Después borra el
    fichero. Idempotente."""
    t0 = time.monotonic()
    nodo.ssh(NODO, f"pkill -TERM -f '{PATRON_TIMEOUT}'; pkill -TERM -f '{PATRON_PROC}'; true",
             timeout=20)
    pr = procesos()
    while pr.get("procesos") and time.monotonic() - t0 < max_s:
        time.sleep(1)
        pr = procesos()
    if pr.get("procesos"):
        nodo.ssh(NODO, f"pkill -KILL -f '{PATRON_TIMEOUT}'; pkill -KILL -f '{PATRON_PROC}'; true",
                 timeout=20)
        time.sleep(1)
    nodo.ssh(NODO, f"rm -f {FICHERO}; rmdir {DIR_FICHERO} 2>/dev/null; true", timeout=20)
    pr = procesos()
    return {"tardo_s": round(time.monotonic() - t0, 1), **pr}


# ============================================================
# Interfaz del motor
# ============================================================

def preparar(params: dict | None = None, estado_dir=None) -> dict:
    """CONDICIÓN PREVIA, antes de la guardia: lanza la demanda de fondo."""
    return disco.preparar_fondo("s23", _params(params))


def inject(run_id: str, params: dict | None = None, estado_dir=None) -> dict:
    d = _d(estado_dir)
    p = _params(params)
    fondo = ram.exigir_fondo()
    previos = procesos()
    if "error" in previos or previos["procesos"] or previos.get("fichero_bytes") is not None:
        raise RuntimeError(f"no se puede inyectar: ya hay restos de la avería o no se lee {NODO}: "
                           f"{json.dumps(previos)}")
    ctl.guardar_params(d, p)
    registro = {
        "run_id": run_id, "averia_id": AVERIA_ID, "nombre": NOMBRE, "nodo": NODO,
        "cluster": CLUSTER, "namespace": NAMESPACE, "workload": WORKLOAD, "params": p,
        "antes": disco.efecto_disco(), "fondo": ram.fondo_resumen(fondo),
        "t_inject": dem.ahora_iso(), "lanzamiento": lanzar(p),
    }
    time.sleep(3)
    pr = procesos()
    registro["proceso"] = pr
    with open(d / FICHERO_REGISTRO, "a", encoding="utf-8") as f:
        f.write(json.dumps(registro, ensure_ascii=False) + "\n")
    if not presente(pr, p):
        raise RuntimeError(f"el proceso no está en marcha en {NODO} tras lanzarlo: {json.dumps(pr)}")
    return registro


def verificar_activa(estado_dir=None) -> dict:
    p = ctl.leer_params(_d(estado_dir), PARAMS_POR_DEFECTO)
    pr = procesos()
    fondo = dem.FONDO.presencia()
    return {"ok": presente(pr, p) and fondo["presente"],
            "evidencia": {"proceso": pr, "fondo": ram.fondo_resumen(fondo),
                          "disco": disco.metricas_disco(), "volumen": disco.journal_target(),
                          "target_registro": dem.efecto_en_target()}}


def revert(estado_dir=None) -> str:
    """Mata el proceso de fog, borra su fichero y para la demanda de fondo. Idempotente."""
    if estado_dir is not None:
        dem.FONDO.copiar_registro(_d(estado_dir))
    try:
        m = matar()
    finally:
        pids = dem.FONDO.parar()
    partes = []
    if "error" in m:
        partes.append(f"NO SE PUDO LEER {NODO}: {m['error']}")
    elif m.get("procesos"):
        partes.append(f"QUEDAN PROCESOS EN {NODO}: {json.dumps(m['procesos'])}")
    elif m.get("fichero_bytes") is not None:
        partes.append(f"QUEDA EL FICHERO {FICHERO} EN {NODO}")
    else:
        partes.append(f"ningún proceso ni fichero de la avería en {NODO} ({m['tardo_s']} s)")
    partes.append(f"demanda de fondo detenida (pids {pids})" if pids else "no había demanda de fondo")
    return "s23: " + " · ".join(partes)


def verificar_retirada(estado_dir=None) -> dict:
    """Retirada = fog leído por SSH sin ningún proceso ni fichero de la avería, y sin demanda."""
    a = dem.FONDO.esperar_ausencia()
    pr = procesos()
    return {"ok": (a["ok"] and "error" not in pr and not pr.get("procesos")
                   and pr.get("fichero_bytes") is None),
            "evidencia": {"fondo": a, "proceso": pr, "target": disco.efecto_disco()}}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    sub = ap.add_subparsers(dest="modo", required=True)
    sub.add_parser("estado", help="solo lectura")
    p = sub.add_parser("probar", help="preparar, inyectar, vigilar y retirar (TOCA EL TESTBED)")
    p.add_argument("--mbs", type=float, default=PARAMS_POR_DEFECTO["mb_s"])
    p.add_argument("--hilos", type=int, default=PARAMS_POR_DEFECTO["hilos"])
    p.add_argument("--base", type=int, default=60)
    p.add_argument("--duracion", type=int, default=300)
    sub.add_parser("revert", help="retirar (TOCA EL TESTBED)")
    args = ap.parse_args(argv)

    if args.modo == "estado":
        print(json.dumps({"activa": verificar_activa(), "retirada": verificar_retirada()},
                         ensure_ascii=False, indent=2, default=str))
        return 0
    if args.modo == "revert":
        print(revert())
        res = verificar_retirada()
        print(json.dumps(res, ensure_ascii=False, indent=2, default=str))
        return 0 if res["ok"] else 1
    return 0 if disco.probar(sys.modules[__name__], {"mb_s": args.mbs, "hilos": args.hilos},
                             args.base, args.duracion, "s23") else 1


if __name__ == "__main__":
    sys.exit(main())
