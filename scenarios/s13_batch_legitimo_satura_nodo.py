#!/usr/bin/env python3
"""
Avería 13 (fase A) · CPU · Un batch legítimo de Kubernetes satura la CPU del nodo.

Pilar: CPU. Acción que la arregla (HIPÓTESIS del Excel): MOVE_WORKLOAD (causante o víctima).
Fuente: CPI2-13. Requisito del Excel: batch configurable; gemela de la 14.

QUÉ INYECTA (diseño aprobado por el autor el 07-12-2026)
  1. CONDICIÓN PREVIA (`preparar()`, antes de la guardia): la DEMANDA DE FONDO moderada de
     `_demanda.FONDO` (decisión 1).
  2. AVERÍA: en fog, el Job `p0-demo/telemetry-compactor` (`_batch.py`, imagen realista
     `telemetry-compactor:1.4.0`, PriorityClass `low-priority-batch`) con `WORKERS` procesos y
     PETICIÓN = LÍMITE de CPU: es un batch LEGÍTIMO, usa la CPU que declara, y aun así deja el nodo
     de fog sin CPU libre para el target. Termina solo con `activeDeadlineSeconds` = `t_max_s`.
  CPU: 2 procesos con 2000m (decidido por el autor el 08-12-2026, «lo que tú recomiendes»): la
  MISMA carga que la 14 (2 procesos, ~1,9 núcleos), pero declarada (petición = límite). Así la
  pareja 13/14 solo se distingue en si el batch declara lo que usa.
  Historia: el 07-12 se decidió 1 proceso con 1000m (tras medir 2000, 1500 y 1000m de tarde, con
  la VM de fog sin recibir parte de su CPU). En la campaña nocturna del 07/08-12 apenas se notó:
  sonda 82–100 %, suma de modos 2,11–2,59, y Claude «sin problema» en 8/15 instantes; de noche
  fog recibe más CPU física (inferencia, #9). La 14 con 2 procesos sí se notó (sonda 32–90 %) y
  fog aguantó. Cada lectura registra la suma de modos de CPU de fog (`cpu_fog_suma_modos`).
  La gemela es la 14: el mismo Job, pero DESBOCADO (pide poco y usa todo el nodo).

PERSISTENCIA: hasta_retirada. El Job sigue hasta su plazo pase lo que pase con el target.
`revert()` borra el Job y para la demanda de fondo.

PRESENTE = el Job existe, no ha terminado y su pod está Running, Y la demanda de fondo envía.
La CPU que usa el batch y la del nodo se guardan como registro.

CLI (todos los subcomandos salvo `estado` tocan el testbed)
  python3 scenarios/s13_batch_legitimo_satura_nodo.py estado
  python3 scenarios/s13_batch_legitimo_satura_nodo.py probar --workers 2 --cpu 2000 --base 120 --duracion 300
  python3 scenarios/s13_batch_legitimo_satura_nodo.py revert
"""

import argparse
import json
import sys
import time
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _batch as batch  # noqa: E402
import _control as ctl  # noqa: E402
import _demanda as dem  # noqa: E402

# ============================================================
# Identidad de la avería (hoja Averías del Excel, ID 13)
# ============================================================

AVERIA_ID = 13
NOMBRE = "Un batch legítimo de Kubernetes satura la CPU del nodo"
GRUPO = "CPU"
PILAR = ["CPU"]
ACCION_HIPOTESIS = "MOVE_WORKLOAD"
PERSISTENCIA = "hasta_retirada"

CLUSTER = dem.CLUSTER
NAMESPACE = dem.NAMESPACE
WORKLOAD = dem.WORKLOAD
SONDA = dem.SONDA
KUBE_FOG = dem.KUBECONFIG_FOG

T_MAX_SEGURIDAD_S = 900

# Hueco de métricas que provoca la propia avería en fog y que el motor no cuenta como caída del
# cluster (decidido por el autor el 07-12-2026; ver motor/salud.py). Con la CPU de fog saturada, su
# VM no recibe la CPU y sus scrapes fallan: en s12 run_001 del 07-12, cAdvisor ~75–135 s sin
# lecturas buenas. Con más de 180 s sin ninguna lectura buena, fog cuenta como caído.
HUECO_METRICAS_TOLERADO_S = {"fog": 180}

PARAMS_POR_DEFECTO = {
    "workers": 2,                                     # decidido el 08-12-2026 (= carga de la 14)
    "cpu_m": 2000,                                    # petición = límite; decidido el 08-12-2026
    "t_max_s": T_MAX_SEGURIDAD_S,
    "fondo_rps": dem.PARAMS_FONDO["tasa_rps"],        # 100/s desde el 10-12-2026 (M1)
}

ESTADO_DIR_POR_DEFECTO = Path.home() / ".cache" / "p3" / "averias" / "s13"
FICHERO_REGISTRO = "inyecciones.jsonl"

Q_CPU_BATCH = (
    'sum(rate(container_cpu_usage_seconds_total{job="p0-remote-kubelet-cadvisor",cluster="fog",'
    f'namespace="{batch.NAMESPACE}",pod=~"{batch.JOB}.*",container!="",container!="POD"}}[1m]))'
)


def _d(estado_dir) -> Path:
    return dem.estado_dir(estado_dir, ESTADO_DIR_POR_DEFECTO)


def _params(params: dict | None) -> dict:
    return {**PARAMS_POR_DEFECTO, **(params or {})}


def _fondo_resumen(f: dict) -> dict:
    return {k: f.get(k) for k in ("presente", "intentos_por_s", "ok_por_s", "timeouts", "errores",
                                  "conexiones_fallidas_por_s")}


def registro_cpu() -> dict:
    return {**dem.efecto_cpu(), "cpu_batch_cores": dem.prom(Q_CPU_BATCH)}


# ============================================================
# Interfaz del motor
# ============================================================

def preparar(params: dict | None = None, estado_dir=None) -> dict:
    """CONDICIÓN PREVIA, antes de la guardia: lanza la demanda de fondo."""
    p = _params(params)
    antes = dem.efecto_cpu()
    fondo = dem.FONDO.lanzar(f"s13-fondo-{datetime.now():%Y%m%d-%H%M%S}",
                             {"tasa_rps": p["fondo_rps"]})
    return {"t": dem.ahora_iso(), "antes": antes, "fondo": fondo}


def inject(run_id: str, params: dict | None = None, estado_dir=None) -> dict:
    d = _d(estado_dir)
    p = _params(params)
    fondo = dem.FONDO.presencia()
    if not fondo["presente"]:
        raise RuntimeError(f"la condición previa no se cumple al inyectar (sin demanda de fondo): "
                           f"{json.dumps(_fondo_resumen(fondo))}")
    previo = batch.estado_job(KUBE_FOG)
    if previo.get("existe") or "error" in previo:
        raise RuntimeError(f"no se puede inyectar: ya hay un Job {batch.JOB} o no se lee: {previo}")
    cap = batch.capacidad_cpu(KUBE_FOG)
    if "error" in cap or cap["libre_m"] < p["cpu_m"]:
        raise RuntimeError(f"no cabe el batch en fog ({p['cpu_m']}m): {cap}")
    ctl.guardar_params(d, p)
    registro = {
        "run_id": run_id, "averia_id": AVERIA_ID, "nombre": NOMBRE,
        "cluster": CLUSTER, "namespace": NAMESPACE, "workload": WORKLOAD, "params": p,
        "batch": {"namespace": batch.NAMESPACE, "job": batch.JOB, "imagen": batch.IMAGEN_JOB,
                  "prioridad": batch.PRIORIDAD_BATCH},
        "antes": registro_cpu(), "capacidad_fog": cap, "fondo": _fondo_resumen(fondo),
        "t_inject": dem.ahora_iso(),
    }
    try:
        batch.crear_job(KUBE_FOG, p["workers"], p["cpu_m"], p["cpu_m"], p["t_max_s"])
        registro["job"] = batch.esperar_job_corriendo(KUBE_FOG)
    finally:
        with open(d / FICHERO_REGISTRO, "a", encoding="utf-8") as f:
            f.write(json.dumps(registro, ensure_ascii=False) + "\n")
    return registro


def verificar_activa(estado_dir=None) -> dict:
    e = batch.estado_job(KUBE_FOG)
    fondo = dem.FONDO.presencia()
    return {"ok": batch.job_corriendo(e) and fondo["presente"],
            "evidencia": {"job": e, "fondo": _fondo_resumen(fondo),
                          "target_registro": registro_cpu()}}


def revert(estado_dir=None) -> str:
    """Borra el Job (y espera a que no quede su pod) y para la demanda de fondo. Idempotente."""
    if estado_dir is not None:
        dem.FONDO.copiar_registro(_d(estado_dir))
    # La demanda de fondo se para aunque falle borrar el Job (07-12-2026: en s14, con fog caído,
    # `kubectl delete` agotó su tiempo y la demanda siguió viva hasta su t_max_s). La excepción
    # sigue y el motor no da la retirada por buena.
    try:
        b = batch.borrar_job(KUBE_FOG)
    finally:
        pids = dem.FONDO.parar()
    partes = ["Job borrado" if b["habia_job"] else "no había Job",
              f"demanda de fondo detenida (pids {pids})" if pids else "no había demanda de fondo"]
    if b["pods_restantes"]:
        partes.append(f"QUEDAN PODS: {b['pods_restantes']}")
    return "s13: " + " · ".join(partes)


def verificar_retirada(estado_dir=None) -> dict:
    """Retirada = ni Job ni pods suyos en fog, y sin demanda de fondo."""
    a = dem.FONDO.esperar_ausencia()
    e = batch.estado_job(KUBE_FOG)
    return {"ok": a["ok"] and e.get("existe") is False and not e.get("pods"),
            "evidencia": {"fondo": a, "job": e, "target": registro_cpu()}}


# ============================================================
# Pruebas manuales (TOCAN EL TESTBED)
# ============================================================

def probar(params: dict, base_s: int, duracion_s: int) -> bool:
    """preparar → `base_s` de base → inject → vigilar `duracion_s` → revert (siempre)."""
    d = _d(None)
    run_id = f"s13-prueba-{datetime.now():%Y%m%d-%H%M%S}"
    sano = True
    try:
        prep = preparar(params)
        print(f"preparada: fondo pids {prep['fondo']['pids']}", flush=True)
        t0 = time.monotonic()
        while time.monotonic() - t0 < base_s:
            time.sleep(15)
            print(json.dumps({"t_s": int(time.monotonic() - t0), "fase": "base", **registro_cpu(),
                              "fondo": _fondo_resumen(dem.FONDO.presencia())}), flush=True)
        reg = inject(run_id, params, d)
        print(f"inyectada: pods {json.dumps(reg['job']['pods'])}", flush=True)
        filas = dem.vigilar(verificar_activa, d, duracion_s)
        sano = all(f["activa"] for f in filas)
        if not sano:
            print("AVISO: la avería no estuvo presente en todas las lecturas", flush=True)
    finally:
        print(revert(d), flush=True)
        r = verificar_retirada(d)
        print(f"retirada verificada={r['ok']} · {json.dumps(r['evidencia']['job'])}", flush=True)
        sano = sano and r["ok"]
    return sano


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    sub = ap.add_subparsers(dest="modo", required=True)
    sub.add_parser("estado", help="solo lectura")
    p = sub.add_parser("probar", help="preparar, inyectar, vigilar y retirar (TOCA EL TESTBED)")
    p.add_argument("--workers", type=int, default=PARAMS_POR_DEFECTO["workers"])
    p.add_argument("--cpu", type=int, default=PARAMS_POR_DEFECTO["cpu_m"])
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
    return 0 if probar({"workers": args.workers, "cpu_m": args.cpu}, args.base, args.duracion) else 1


if __name__ == "__main__":
    sys.exit(main())
