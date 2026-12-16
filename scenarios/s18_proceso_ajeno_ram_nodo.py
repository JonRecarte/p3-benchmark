#!/usr/bin/env python3
"""
Avería 18 (fase A) · RAM · Un proceso ajeno a Kubernetes satura la RAM del nodo.

Pilar: RAM. Acción que la arregla (HIPÓTESIS del Excel): MOVE_WORKLOAD. Fuente: Komodor-SCALE26.
Nota del Excel: «Acotar la inyección para no matar K3s».

QUÉ INYECTA (diseño aprobado por el autor el 08-12-2026, decisión D3)
  1. CONDICIÓN PREVIA (`preparar()`, antes de la guardia): la DEMANDA DE FONDO de
     `_demanda.FONDO` (decisión D1).
  2. AVERÍA: en el HOST de fog (no en un pod), por SSH (`_nodo.py`), un proceso que RETIENE
     `mem_mi` MiB con muy poca CPU: un agente de spool (`edge-spool`) que reserva su búfer de una
     vez y toca una vez cada 10 s cada página para mantenerlo residente (~0,3 % de CPU). Corre fuera
     de Kubernetes: ningún pod lo explica; en Prometheus solo se ve la memoria del nodo
     (node-exporter) y su efecto en el target. ACOTADO para no matar K3s:
       · tamaño FIJO (`mem_mi`), sin crecer;
       · `oom_score_adj=1000`: si el kernel tiene que matar algo, lo mata a él primero;
       · dentro de `timeout`: se apaga solo a `t_max_s` aunque el motor muera.
     (No `xz -9`: su memoria va con 1 núcleo de CPU y sería una avería de CPU; decisión D3.)
  Tamaño: ver PARAMS_POR_DEFECTO (R3, 08-12-2026; CLAUDE.md §7.1). Medido en R3, con la demanda de
  fondo: 400 MiB → fog con ~650–680 MiB disponibles y el target igual (sonda 100 %); 600 MiB →
  ~470–500 MiB disponibles, swap-in de hasta ~70 páginas/s, sonda 98–100 % y latencia de hasta
  ~250 ms (base ~130–160 ms); 800 MiB → el SSH a fog dejó de responder al lanzarlo (la inyección
  falló; la retirada mató el proceso en 11,5 s y dejó ~450 MB en el swap de fog).

PERSISTENCIA: hasta_retirada. `revert()` lo mata (TERM y, si queda, KILL) y para la demanda.

PRESENTE = hay en fog un proceso `edge-spool` con exactamente ese tamaño, en marcha (ni parado ni
zombi), Y la demanda de fondo envía. La memoria del nodo y del proceso se guardan como registro.
La lectura del proceso por SSH reintenta (3 intentos, `_nodo.leer`, 09-12-2026): en la campaña
nocturna del 08→09-12, con 590–720 MB de swap previo en fog, 600 MiB provocaron thrashing (swap-in
754–1336 páginas/s, sonda 0–93 %) y el SSH no contestó: run_002 dio «ausente» en t120 con el proceso
vivo (seguía en t300) y run_003 no pudo comprobar el lanzamiento. Lanzar y matar no se reintentan.

CLI (todos los subcomandos salvo `estado` tocan el testbed)
  python3 scenarios/s18_proceso_ajeno_ram_nodo.py estado
  python3 scenarios/s18_proceso_ajeno_ram_nodo.py probar --mem 600 --base 60 --duracion 300
  python3 scenarios/s18_proceso_ajeno_ram_nodo.py revert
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
import _nodo as nodo  # noqa: E402
import _ram as ram  # noqa: E402

AVERIA_ID = 18
NOMBRE = "Un proceso ajeno a Kubernetes satura la RAM del nodo"
GRUPO = "RAM"
PILAR = ["RAM"]
ACCION_HIPOTESIS = "MOVE_WORKLOAD"
PERSISTENCIA = "hasta_retirada"

CLUSTER = dem.CLUSTER
NAMESPACE = dem.NAMESPACE
WORKLOAD = dem.WORKLOAD
SONDA = dem.SONDA
NODO = "fog"

T_MAX_SEGURIDAD_S = 900

# Hueco de métricas que provoca la propia avería en fog y que el motor no cuenta como caída del
# cluster (la misma regla que 12–14, aprobada para 18–20 el 08-12-2026; ver motor/salud.py).
HUECO_METRICAS_TOLERADO_S = {"fog": 180}

PARAMS_POR_DEFECTO = {
    "mem_mi": 600,                                    # R3: 400 casi no se nota; 800 congela fog
    "t_max_s": T_MAX_SEGURIDAD_S,
    "fondo_rps": dem.PARAMS_FONDO["tasa_rps"],        # 100/s desde el 10-12-2026 (M1)
}

ESTADO_DIR_POR_DEFECTO = ram.estado_dir_por_defecto("s18")
FICHERO_REGISTRO = "inyecciones.jsonl"

NOMBRE_PROCESO = "edge-spool"
PATRON_PROC = rf"^{NOMBRE_PROCESO} - --spool-mb [0-9]+$"
PATRON_TIMEOUT = rf"^timeout -k 10 [0-9]+ bash -c .*exec -a {NOMBRE_PROCESO} python3 - --spool-mb [0-9]+$"

# El agente: reserva el búfer de una vez y lo mantiene residente tocando cada página cada 10 s.
CODIGO = """import sys, time
mb = int(sys.argv[sys.argv.index("--spool-mb") + 1])
buf = bytearray(mb * 1048576)
n = len(buf)
for i in range(0, n, 4096):
    buf[i] = 1
while True:
    time.sleep(10)
    for i in range(0, n, 4096):
        buf[i] ^= 1
"""


def _d(estado_dir) -> Path:
    return dem.estado_dir(estado_dir, ESTADO_DIR_POR_DEFECTO)


def _params(params: dict | None) -> dict:
    return {**PARAMS_POR_DEFECTO, **(params or {})}


def args_proceso(p: dict) -> str:
    return f"{NOMBRE_PROCESO} - --spool-mb {int(p['mem_mi'])}"


# ============================================================
# El proceso en el nodo
# ============================================================

def procesos() -> dict:
    """Procesos de la avería en fog: pid, estado, segundos vivo, CPU acumulada, RSS (MiB) y línea
    de órdenes, y los intentos de lectura usados. Lectura con reintentos (`_nodo.leer`): con fog en
    thrashing el SSH puede no contestar (09-12-2026, run_002 y run_003). Nunca lanza: si fallan
    todos los intentos, `error`."""
    orden = (f"for p in $(pgrep -f '{PATRON_PROC}') $(pgrep -f '{PATRON_TIMEOUT}'); do "
             "ps -o pid=,stat=,etimes=,time=,rss=,args= -p $p; done")
    r, intentos = nodo.leer(NODO, orden, timeout=20, codigos_ok=(0, 1))
    if r.returncode not in (0, 1):
        return {"error": (r.stderr or "").strip()[:200], "codigo": r.returncode,
                "intentos": intentos}
    filas = []
    for linea in r.stdout.splitlines():
        m = re.match(r"\s*(\d+)\s+(\S+)\s+(\d+)\s+(\S+)\s+(\d+)\s+(.*)$", linea)
        if m:
            filas.append({"pid": int(m[1]), "stat": m[2], "vivo_s": int(m[3]), "cpu": m[4],
                          "rss_mi": round(int(m[5]) / 1024, 1), "args": m[6].strip()})
    return {"procesos": filas, "intentos": intentos}


def presente(pr: dict, p: dict) -> bool:
    """Hay un edge-spool con el tamaño de estos parámetros, ni parado (T) ni zombi (Z)."""
    return any(f["args"] == args_proceso(p) and f["stat"][:1] not in ("T", "Z")
               for f in pr.get("procesos", []))


def lanzar(p: dict) -> dict:
    orden = (f"setsid nohup timeout -k 10 {int(p['t_max_s'])} bash -c "
             f"'echo 1000 >/proc/self/oom_score_adj; exec -a {NOMBRE_PROCESO} python3 - "
             f"--spool-mb {int(p['mem_mi'])}' >/dev/null 2>&1 <<'PYEOF' &\n{CODIGO}PYEOF\necho $!")
    r = nodo.ssh(NODO, orden, timeout=20)
    if r.returncode != 0:
        raise RuntimeError(f"no se pudo lanzar el proceso en {NODO}: {(r.stderr or '').strip()[:200]}")
    return {"t": dem.ahora_iso(), "pid_lanzador": (r.stdout or "").strip(), "orden": args_proceso(p)}


def matar(max_s: float = 15) -> dict:
    """TERM al timeout y al proceso; si a los `max_s` queda alguno, KILL. Idempotente."""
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
        pr = procesos()
    return {"tardo_s": round(time.monotonic() - t0, 1), **pr}


def oom_score(pr: dict) -> list:
    """`oom_score_adj` de cada proceso edge-spool (debe ser 1000). Solo registro; nunca lanza."""
    pids = [f["pid"] for f in pr.get("procesos", []) if f["args"].startswith(NOMBRE_PROCESO)]
    if not pids:
        return []
    r = nodo.ssh(NODO, "; ".join(f"cat /proc/{x}/oom_score_adj" for x in pids), timeout=20)
    return (r.stdout or "").split()


# ============================================================
# Interfaz del motor
# ============================================================

def preparar(params: dict | None = None, estado_dir=None) -> dict:
    """CONDICIÓN PREVIA, antes de la guardia: lanza la demanda de fondo."""
    p = _params(params)
    antes = dem.efecto_ram()
    return {"t": dem.ahora_iso(), "antes": antes, "fondo": ram.lanzar_fondo("s18", p)}


def inject(run_id: str, params: dict | None = None, estado_dir=None) -> dict:
    d = _d(estado_dir)
    p = _params(params)
    fondo = ram.exigir_fondo()
    previos = procesos()
    if "error" in previos or previos["procesos"]:
        raise RuntimeError(f"no se puede inyectar: ya hay procesos de la avería o no se lee {NODO}: "
                           f"{json.dumps(previos)}")
    ctl.guardar_params(d, p)
    registro = {
        "run_id": run_id, "averia_id": AVERIA_ID, "nombre": NOMBRE, "nodo": NODO,
        "cluster": CLUSTER, "namespace": NAMESPACE, "workload": WORKLOAD, "params": p,
        "antes": dem.efecto_ram(), "fondo": ram.fondo_resumen(fondo), "t_inject": dem.ahora_iso(),
        "lanzamiento": lanzar(p),
    }
    time.sleep(3)
    pr = procesos()
    registro["proceso"] = pr
    registro["oom_score_adj"] = oom_score(pr)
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
                          "target_registro": dem.efecto_ram()}}


def revert(estado_dir=None) -> str:
    """Mata el proceso de fog y para la demanda de fondo. Idempotente."""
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
    else:
        partes.append(f"ningún proceso de la avería en {NODO} ({m['tardo_s']} s)")
    partes.append(f"demanda de fondo detenida (pids {pids})" if pids else "no había demanda de fondo")
    return "s18: " + " · ".join(partes)


def verificar_retirada(estado_dir=None) -> dict:
    """Retirada = fog leído por SSH sin ningún proceso de la avería, y sin demanda de fondo."""
    a = dem.FONDO.esperar_ausencia()
    pr = procesos()
    return {"ok": a["ok"] and "error" not in pr and not pr.get("procesos"),
            "evidencia": {"fondo": a, "proceso": pr, "target": dem.efecto_ram()}}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    sub = ap.add_subparsers(dest="modo", required=True)
    sub.add_parser("estado", help="solo lectura")
    p = sub.add_parser("probar", help="preparar, inyectar, vigilar y retirar (TOCA EL TESTBED)")
    p.add_argument("--mem", type=int, default=PARAMS_POR_DEFECTO["mem_mi"])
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
    return 0 if ram.probar(sys.modules[__name__], {"mem_mi": args.mem}, args.base, args.duracion,
                           "s18") else 1


if __name__ == "__main__":
    sys.exit(main())
