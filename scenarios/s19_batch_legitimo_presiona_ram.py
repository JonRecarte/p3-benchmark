#!/usr/bin/env python3
"""
Avería 19 (fase A) · RAM · Un batch legítimo de Kubernetes presiona la RAM del nodo.

Pilar: RAM. Acción que la arregla (HIPÓTESIS del Excel): MOVE_WORKLOAD. Fuentes: Komodor-SCALE26,
HuangGray17. Nota del Excel: «Batch configurable; gemela de la 20».

QUÉ INYECTA (diseño aprobado por el autor el 08-12-2026, decisión D4)
  1. CONDICIÓN PREVIA (`preparar()`, antes de la guardia): la DEMANDA DE FONDO de
     `_demanda.FONDO` (decisión D1).
  2. AVERÍA: en fog, el Job `telemetry-compactor` (namespace p0-demo, PriorityClass
     `low-priority-batch`) con la imagen 1.5.0 (workloads/telemetry-compactor-1.5.0): trae los
     segmentos del almacén de origen (espera de E/S, casi sin CPU) y los guarda descomprimidos en
     una caché de `CACHE_MB` MB para los agregados por hora. Es LEGÍTIMO: la caché tiene tamaño y
     el Job DECLARA la memoria que usa (petición = límite = caché + margen). Llena la caché en
     ~1–2 min y se queda ahí: el nodo se queda con poca memoria libre, el kernel recupera caché de
     página y mueve páginas a swap, y el target (que no ha cambiado) lo nota.
  Tamaño: ver PARAMS_POR_DEFECTO (R4, 08-12-2026; CLAUDE.md §7.1). Medido en R4: con 600 MB, swap-in
  de fog de hasta ~1700 páginas/s, sonda 62–100 % y más de 1 min sin lecturas de cAdvisor; con 900
  MB, fog se quedó sin API (TLS handshake timeout), el `revert()` no pudo comprobar el borrado y
  fog no volvió hasta que el Job llegó a su plazo. Con 400 MB (R4b): ~450 MiB en el batch, fog con
  ~625–660 MiB disponibles, una ráfaga de swap-in (~750–950 páginas/s) al llenar la caché con la
  sonda al 87–98 %, y después sonda 98–100 % con latencia algo más alta; fog entero.

PERSISTENCIA: hasta_retirada. El Job termina solo a `t_max_s` (`activeDeadlineSeconds`) aunque el
motor muera. `revert()` lo borra y para la demanda.

PRESENTE = el Job existe, no ha terminado y tiene un pod Running, Y la demanda de fondo envía. La
memoria del batch y del nodo se guardan como registro.

CLI (todos los subcomandos salvo `estado` tocan el testbed)
  python3 scenarios/s19_batch_legitimo_presiona_ram.py estado
  python3 scenarios/s19_batch_legitimo_presiona_ram.py probar --cache 400 --base 60 --duracion 300
  python3 scenarios/s19_batch_legitimo_presiona_ram.py revert
"""

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _batch as batch  # noqa: E402
import _control as ctl  # noqa: E402
import _demanda as dem  # noqa: E402
import _ram as ram  # noqa: E402

AVERIA_ID = 19
NOMBRE = "Un batch legítimo de Kubernetes presiona la RAM del nodo"
GRUPO = "RAM"
PILAR = ["RAM"]
ACCION_HIPOTESIS = "MOVE_WORKLOAD"
PERSISTENCIA = "hasta_retirada"

CLUSTER = dem.CLUSTER
NAMESPACE = dem.NAMESPACE
WORKLOAD = dem.WORKLOAD
SONDA = dem.SONDA
KUBE_FOG = dem.KUBECONFIG_FOG

T_MAX_SEGURIDAD_S = 900

# La misma regla que 12–14, aprobada para 18–20 el 08-12-2026 (ver motor/salud.py).
HUECO_METRICAS_TOLERADO_S = {"fog": 180}

MARGEN_MEMORIA_MI = 128          # procesos de Python fuera de la caché (medido en local: ~80 MiB con 3)

PARAMS_POR_DEFECTO = {
    "workers": 3,
    "cache_mb": 400,                                  # R4: 600 y 900 hunden fog (ver docstring)
    "cpu_m": 250,                                     # petición = límite
    "t_max_s": T_MAX_SEGURIDAD_S,
    "fondo_rps": dem.PARAMS_FONDO["tasa_rps"],        # 100/s desde el 10-12-2026 (M1)
}

ESTADO_DIR_POR_DEFECTO = ram.estado_dir_por_defecto("s19")
FICHERO_REGISTRO = "inyecciones.jsonl"


def _d(estado_dir) -> Path:
    return dem.estado_dir(estado_dir, ESTADO_DIR_POR_DEFECTO)


def _params(params: dict | None) -> dict:
    return {**PARAMS_POR_DEFECTO, **(params or {})}


def memoria_mi(p: dict) -> int:
    """Memoria que declara el Job (petición = límite): la caché más el margen."""
    return int(p["cache_mb"] * 1e6 / 2**20) + MARGEN_MEMORIA_MI


def job(p: dict) -> dict:
    """Argumentos de `_batch.crear_job` para estos parámetros."""
    m = memoria_mi(p)
    return {"workers": p["workers"], "cpu_peticion_m": p["cpu_m"], "cpu_limite_m": p["cpu_m"],
            "deadline_s": p["t_max_s"], "imagen": batch.IMAGEN_JOB_CACHE,
            "env": {"CACHE_MB": p["cache_mb"]}, "mem_peticion_mi": m, "mem_limite_mi": m}


# ============================================================
# Interfaz del motor
# ============================================================

def preparar(params: dict | None = None, estado_dir=None) -> dict:
    """CONDICIÓN PREVIA, antes de la guardia: lanza la demanda de fondo."""
    p = _params(params)
    antes = dem.efecto_ram()
    return {"t": dem.ahora_iso(), "antes": antes, "fondo": ram.lanzar_fondo("s19", p)}


def inject(run_id: str, params: dict | None = None, estado_dir=None) -> dict:
    d = _d(estado_dir)
    p = _params(params)
    fondo = ram.exigir_fondo()
    previo = batch.estado_job(KUBE_FOG)
    if previo.get("existe") or "error" in previo:
        raise RuntimeError(f"no se puede inyectar: ya hay un Job {batch.JOB} o no se lee: {previo}")
    j = job(p)
    cap_mem = batch.capacidad_mem(KUBE_FOG)
    cap_cpu = batch.capacidad_cpu(KUBE_FOG)
    if ("error" in cap_mem or "error" in cap_cpu or cap_mem["libre_mi"] < j["mem_peticion_mi"]
            or cap_cpu["libre_m"] < j["cpu_peticion_m"]):
        raise RuntimeError(f"no cabe el batch en fog: {cap_mem} · {cap_cpu}")
    ctl.guardar_params(d, p)
    registro = {
        "run_id": run_id, "averia_id": AVERIA_ID, "nombre": NOMBRE,
        "cluster": CLUSTER, "namespace": NAMESPACE, "workload": WORKLOAD, "params": p,
        "batch": {"namespace": batch.NAMESPACE, "job": batch.JOB, **j,
                  "prioridad": batch.PRIORIDAD_BATCH},
        "antes": ram.registro_batch(), "capacidad_fog": {"mem": cap_mem, "cpu": cap_cpu},
        "fondo": ram.fondo_resumen(fondo), "t_inject": dem.ahora_iso(),
    }
    try:
        batch.crear_job(KUBE_FOG, **j)
        registro["job"] = batch.esperar_job_corriendo(KUBE_FOG)
    finally:
        with open(d / FICHERO_REGISTRO, "a", encoding="utf-8") as f:
            f.write(json.dumps(registro, ensure_ascii=False) + "\n")
    return registro


def verificar_activa(estado_dir=None) -> dict:
    e = batch.estado_job(KUBE_FOG)
    fondo = dem.FONDO.presencia()
    return {"ok": batch.job_corriendo(e) and fondo["presente"],
            "evidencia": {"job": e, "fondo": ram.fondo_resumen(fondo),
                          "target_registro": ram.registro_batch()}}


def revert(estado_dir=None) -> str:
    """Borra el Job (y espera a que no quede su pod) y para la demanda de fondo. Idempotente."""
    if estado_dir is not None:
        dem.FONDO.copiar_registro(_d(estado_dir))
    try:
        b = batch.borrar_job(KUBE_FOG)
    finally:
        pids = dem.FONDO.parar()
    partes = ["Job borrado" if b["habia_job"] else "no había Job",
              f"demanda de fondo detenida (pids {pids})" if pids else "no había demanda de fondo"]
    if b["pods_restantes"]:
        partes.append(f"QUEDAN PODS: {b['pods_restantes']}")
    return "s19: " + " · ".join(partes)


def verificar_retirada(estado_dir=None) -> dict:
    """Retirada = ni Job ni pods suyos en fog, y sin demanda de fondo."""
    a = dem.FONDO.esperar_ausencia()
    e = batch.estado_job(KUBE_FOG)
    return {"ok": a["ok"] and e.get("existe") is False and not e.get("pods"),
            "evidencia": {"fondo": a, "job": e, "target": ram.registro_batch()}}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    sub = ap.add_subparsers(dest="modo", required=True)
    sub.add_parser("estado", help="solo lectura")
    p = sub.add_parser("probar", help="preparar, inyectar, vigilar y retirar (TOCA EL TESTBED)")
    p.add_argument("--cache", type=int, default=PARAMS_POR_DEFECTO["cache_mb"])
    p.add_argument("--workers", type=int, default=PARAMS_POR_DEFECTO["workers"])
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
    return 0 if ram.probar(sys.modules[__name__], {"cache_mb": args.cache, "workers": args.workers},
                           args.base, args.duracion, "s19") else 1


if __name__ == "__main__":
    sys.exit(main())
