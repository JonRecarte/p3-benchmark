#!/usr/bin/env python3
"""
Avería 12 (fase A) · CPU · Un proceso ajeno a Kubernetes satura la CPU del nodo.

Pilar: CPU. Acción que la arregla (HIPÓTESIS del Excel): MOVE_WORKLOAD. Fuentes: CPI2-13, Ghosh22.

QUÉ INYECTA (diseño aprobado por el autor el 07-12-2026)
  1. CONDICIÓN PREVIA (`preparar()`, antes de la guardia): la DEMANDA DE FONDO moderada de
     `_demanda.FONDO` (decisión 1), para que el target tenga trabajo con el que notar que le
     quitan CPU.
  2. AVERÍA: en el HOST de fog (no en un pod), por SSH (`_nodo.py`), un proceso con nombre y
     forma realistas, una compresión de copia de seguridad: `xz -T<hilos> -<nivel> -c`, que lee
     de /dev/urandom y escribe en /dev/null (sin disco: es solo CPU). Corre fuera de Kubernetes:
     ningún pod lo explica; en Prometheus solo se ve la CPU del nodo (node-exporter) y su efecto
     en el target. Va dentro de `timeout`: se apaga solo a `t_max_s` aunque el motor muera.
  Hilos: 1 (decidido por el autor el 07-12-2026 tras medir 2 y 1). Con cualquiera de los dos, la
  VM de fog deja de recibir parte de su CPU (node-exporter la ve casi ociosa, todo fog se
  ralentiza y hay congelaciones de segundos; §7.1). El efecto en el target es casi el mismo y
  con 1 hilo fog sufre menos. Cada lectura registra la suma de modos de CPU de fog
  (`cpu_fog_suma_modos` de `_demanda.efecto_cpu()`) para caracterizar esa desviación por run.
  Nivel 3: ~32 MiB por hilo (con -9 serían ~674 MiB por hilo y la avería sería de RAM).

PERSISTENCIA: hasta_retirada. El proceso sigue pase lo que pase con los workloads.
`revert()` lo mata (TERM y, si queda, KILL) y para la demanda de fondo.

PRESENTE = hay en fog un proceso `xz` con exactamente esa línea de órdenes, en marcha (ni parado
ni zombi), Y la demanda de fondo envía. La CPU del nodo se guarda como registro.
La lectura del proceso por SSH reintenta (3 intentos, `_nodo.leer`; aplicado el 09-12-2026, como en
s18): un fallo de lectura no es una avería ausente. Lanzar y matar no se reintentan.

CLI (todos los subcomandos salvo `estado` tocan el testbed)
  python3 scenarios/s12_proceso_ajeno_nodo.py estado
  python3 scenarios/s12_proceso_ajeno_nodo.py probar --hilos 1 --base 120 --duracion 300
  python3 scenarios/s12_proceso_ajeno_nodo.py revert
"""

import argparse
import json
import re
import sys
import time
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _control as ctl  # noqa: E402
import _demanda as dem  # noqa: E402
import _nodo as nodo  # noqa: E402

# ============================================================
# Identidad de la avería (hoja Averías del Excel, ID 12)
# ============================================================

AVERIA_ID = 12
NOMBRE = "Un proceso ajeno a Kubernetes satura la CPU del nodo"
GRUPO = "CPU"
PILAR = ["CPU"]
ACCION_HIPOTESIS = "MOVE_WORKLOAD"
PERSISTENCIA = "hasta_retirada"

CLUSTER = dem.CLUSTER          # el nodo de fog es el del target
NAMESPACE = dem.NAMESPACE
WORKLOAD = dem.WORKLOAD
SONDA = dem.SONDA
NODO = "fog"

T_MAX_SEGURIDAD_S = 900

# Hueco de métricas que provoca la propia avería en fog y que el motor no cuenta como caída del
# cluster (decidido por el autor el 07-12-2026; ver motor/salud.py). Con la CPU de fog saturada, su
# VM no recibe la CPU y sus scrapes fallan: en s12 run_001 del 07-12, cAdvisor ~75–135 s sin
# lecturas buenas. Con más de 180 s sin ninguna lectura buena, fog cuenta como caído.
HUECO_METRICAS_TOLERADO_S = {"fog": 180}

PARAMS_POR_DEFECTO = {
    "hilos": 1,                                       # decidido el 07-12-2026 (medidos 2 y 1)
    "nivel": 3,
    "t_max_s": T_MAX_SEGURIDAD_S,
    "fondo_rps": dem.PARAMS_FONDO["tasa_rps"],        # 100/s desde el 10-12-2026 (M1)
}

ESTADO_DIR_POR_DEFECTO = Path.home() / ".cache" / "p3" / "averias" / "s12"
FICHERO_REGISTRO = "inyecciones.jsonl"

# Patrones (pgrep/pkill -f, anclados): casan con el proceso y su `timeout`, no con la shell que
# los lanza ni con la del propio pgrep (su línea de órdenes empieza por «bash» o «sh»).
PATRON_XZ = r"^xz -T[0-9]+ -[0-9] -c$"
PATRON_TIMEOUT = r"^timeout -k 10 [0-9]+ xz -T[0-9]+ -[0-9] -c$"


def _d(estado_dir) -> Path:
    return dem.estado_dir(estado_dir, ESTADO_DIR_POR_DEFECTO)


def _params(params: dict | None) -> dict:
    return {**PARAMS_POR_DEFECTO, **(params or {})}


def orden_xz(p: dict) -> str:
    return f"xz -T{int(p['hilos'])} -{int(p['nivel'])} -c"


def _fondo_resumen(f: dict) -> dict:
    return {k: f.get(k) for k in ("presente", "intentos_por_s", "ok_por_s", "timeouts", "errores",
                                  "conexiones_fallidas_por_s")}


# ============================================================
# El proceso en el nodo
# ============================================================

def procesos() -> dict:
    """Procesos xz/timeout de la avería en fog: pid, estado, segundos vivo, CPU acumulada y línea
    de órdenes, y los intentos de lectura usados. Lectura con reintentos (`_nodo.leer`, como s18
    desde el 09-12-2026). Nunca lanza: si fallan todos los intentos, `error`."""
    orden = (f"for p in $(pgrep -f '{PATRON_XZ}') $(pgrep -f '{PATRON_TIMEOUT}'); do "
             "ps -o pid=,stat=,etimes=,time=,args= -p $p; done")
    r, intentos = nodo.leer(NODO, orden, timeout=20, codigos_ok=(0, 1))
    if r.returncode not in (0, 1):
        return {"error": (r.stderr or "").strip()[:200], "codigo": r.returncode,
                "intentos": intentos}
    filas = []
    for linea in r.stdout.splitlines():
        m = re.match(r"\s*(\d+)\s+(\S+)\s+(\d+)\s+(\S+)\s+(.*)$", linea)
        if m:
            filas.append({"pid": int(m[1]), "stat": m[2], "vivo_s": int(m[3]), "cpu": m[4],
                          "args": m[5].strip()})
    return {"procesos": filas, "intentos": intentos}


def presente(pr: dict, p: dict) -> bool:
    """Hay un xz con la orden exacta de estos parámetros, ni parado (T) ni zombi (Z)."""
    return any(f["args"] == orden_xz(p) and f["stat"][:1] not in ("T", "Z")
               for f in pr.get("procesos", []))


def lanzar(p: dict) -> dict:
    orden = (f"setsid nohup timeout -k 10 {int(p['t_max_s'])} {orden_xz(p)} "
             "</dev/urandom >/dev/null 2>&1 & echo $!")
    r = nodo.ssh(NODO, orden, timeout=20)
    if r.returncode != 0:
        raise RuntimeError(f"no se pudo lanzar el proceso en {NODO}: {(r.stderr or '').strip()[:200]}")
    return {"t": dem.ahora_iso(), "pid_lanzador": (r.stdout or "").strip(), "orden": orden_xz(p)}


def matar(max_s: float = 15) -> dict:
    """TERM al timeout y al xz; si a los `max_s` queda alguno, KILL. Idempotente."""
    t0 = time.monotonic()
    nodo.ssh(NODO, f"pkill -TERM -f '{PATRON_TIMEOUT}'; pkill -TERM -f '{PATRON_XZ}'; true",
             timeout=20)
    pr = procesos()
    while pr.get("procesos") and time.monotonic() - t0 < max_s:
        time.sleep(1)
        pr = procesos()
    if pr.get("procesos"):
        nodo.ssh(NODO, f"pkill -KILL -f '{PATRON_TIMEOUT}'; pkill -KILL -f '{PATRON_XZ}'; true",
                 timeout=20)
        time.sleep(1)
        pr = procesos()
    return {"tardo_s": round(time.monotonic() - t0, 1), **pr}


# ============================================================
# Interfaz del motor
# ============================================================

def preparar(params: dict | None = None, estado_dir=None) -> dict:
    """CONDICIÓN PREVIA, antes de la guardia: lanza la demanda de fondo."""
    p = _params(params)
    antes = dem.efecto_cpu()
    fondo = dem.FONDO.lanzar(f"s12-fondo-{datetime.now():%Y%m%d-%H%M%S}",
                             {"tasa_rps": p["fondo_rps"]})
    return {"t": dem.ahora_iso(), "antes": antes, "fondo": fondo}


def inject(run_id: str, params: dict | None = None, estado_dir=None) -> dict:
    d = _d(estado_dir)
    p = _params(params)
    fondo = dem.FONDO.presencia()
    if not fondo["presente"]:
        raise RuntimeError(f"la condición previa no se cumple al inyectar (sin demanda de fondo): "
                           f"{json.dumps(_fondo_resumen(fondo))}")
    previos = procesos()
    if "error" in previos or previos["procesos"]:
        raise RuntimeError(f"no se puede inyectar: ya hay procesos de la avería o no se lee {NODO}: "
                           f"{json.dumps(previos)}")
    ctl.guardar_params(d, p)
    registro = {
        "run_id": run_id, "averia_id": AVERIA_ID, "nombre": NOMBRE, "nodo": NODO,
        "cluster": CLUSTER, "namespace": NAMESPACE, "workload": WORKLOAD, "params": p,
        "antes": dem.efecto_cpu(), "fondo": _fondo_resumen(fondo), "t_inject": dem.ahora_iso(),
        "lanzamiento": lanzar(p),
    }
    time.sleep(2)
    pr = procesos()
    registro["procesos"] = pr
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
            "evidencia": {"proceso": pr, "fondo": _fondo_resumen(fondo),
                          "target_registro": dem.efecto_cpu()}}


def revert(estado_dir=None) -> str:
    """Mata el proceso de fog y para la demanda de fondo. Idempotente."""
    if estado_dir is not None:
        dem.FONDO.copiar_registro(_d(estado_dir))
    # La demanda de fondo se para aunque falle matar el proceso (07-12-2026: en s14 un fallo al
    # retirar la dejó viva). Si falla, la excepción sigue y el motor no da la retirada por buena.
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
    return "s12: " + " · ".join(partes)


def verificar_retirada(estado_dir=None) -> dict:
    """Retirada = fog leído por SSH sin ningún proceso de la avería, y sin demanda de fondo."""
    a = dem.FONDO.esperar_ausencia()
    pr = procesos()
    return {"ok": a["ok"] and "error" not in pr and not pr.get("procesos"),
            "evidencia": {"fondo": a, "proceso": pr, "target": dem.efecto_cpu()}}


# ============================================================
# Pruebas manuales (TOCAN EL TESTBED)
# ============================================================

def probar(hilos: int, base_s: int, duracion_s: int) -> bool:
    """preparar → `base_s` de base → inject → vigilar `duracion_s` → revert (siempre)."""
    d = _d(None)
    run_id = f"s12-prueba-{datetime.now():%Y%m%d-%H%M%S}"
    sano = True
    try:
        prep = preparar({"hilos": hilos})
        print(f"preparada: fondo pids {prep['fondo']['pids']}", flush=True)
        t0 = time.monotonic()
        while time.monotonic() - t0 < base_s:
            time.sleep(15)
            print(json.dumps({"t_s": int(time.monotonic() - t0), "fase": "base",
                              **dem.efecto_cpu(),
                              "fondo": _fondo_resumen(dem.FONDO.presencia())}), flush=True)
        reg = inject(run_id, {"hilos": hilos}, d)
        print(f"inyectada: {json.dumps(reg['procesos'])}", flush=True)
        filas = dem.vigilar(verificar_activa, d, duracion_s)
        sano = all(f["activa"] for f in filas)
        if not sano:
            print("AVISO: la avería no estuvo presente en todas las lecturas", flush=True)
    finally:
        print(revert(d), flush=True)
        r = verificar_retirada(d)
        print(f"retirada verificada={r['ok']} · {json.dumps(r['evidencia']['proceso'])}", flush=True)
        sano = sano and r["ok"]
    return sano


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    sub = ap.add_subparsers(dest="modo", required=True)
    sub.add_parser("estado", help="solo lectura (SSH de lectura a fog)")
    p = sub.add_parser("probar", help="preparar, inyectar, vigilar y retirar (TOCA EL TESTBED)")
    p.add_argument("--hilos", type=int, default=PARAMS_POR_DEFECTO["hilos"])
    p.add_argument("--base", type=int, default=120)
    p.add_argument("--duracion", type=int, default=300)
    sub.add_parser("revert", help="retirar (TOCA EL TESTBED)")
    args = ap.parse_args(argv)

    if args.modo == "estado":
        print(json.dumps({"activa": verificar_activa(), "retirada": verificar_retirada()},
                         ensure_ascii=False, indent=2))
        return 0
    if args.modo == "revert":
        print(revert())
        res = verificar_retirada()
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0 if res["ok"] else 1
    return 0 if probar(args.hilos, args.base, args.duracion) else 1


if __name__ == "__main__":
    sys.exit(main())
