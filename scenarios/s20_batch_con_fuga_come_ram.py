#!/usr/bin/env python3
"""
Avería 20 (fase A) · RAM · Un batch no crítico con fuga se come la RAM del nodo.

Pilar: RAM. Acción que la arregla (HIPÓTESIS del Excel): ISOLATE_WORKLOAD (el batch). Fuentes:
Komodor-SCALE26, CPI2-13. Nota del Excel: «Batch configurable»; gemela de la 19.

QUÉ INYECTA (diseño aprobado por el autor el 08-12-2026, decisión D4)
  1. CONDICIÓN PREVIA (`preparar()`, antes de la guardia): la DEMANDA DE FONDO de
     `_demanda.FONDO` (decisión D1).
  2. AVERÍA: en fog, el Job `telemetry-compactor` (namespace p0-demo, PriorityClass
     `low-priority-batch`) con la imagen 1.5.0 (workloads/telemetry-compactor-1.5.0): trae los
     segmentos del almacén de origen (espera de E/S, casi sin CPU) y los guarda descomprimidos en
     una caché de `CACHE_MB` MB para los agregados por hora. MAL CONFIGURADO: `CACHE_MB=0`, que
     en este programa (como en muchos) significa «sin límite». La caché no suelta nada: el batch
     crece sin parar, a un ritmo que fija el tamaño de segmento (`SAMPLES`, variable propia del
     programa): con 2400 muestras, ~1 MB/s por proceso (con las 6000 por defecto, ~2,5 MB/s).
     Pide poca memoria y NO declara límite: excede su perfil declarado y nada en Kubernetes lo
     frena (el kubelet de fog no desaloja por memoria). El nodo se va quedando sin memoria libre
     (~1 MiB/s). Medido en R5b (08-12-2026): en 420 s el target no lo nota (sonda 100 %); la fuga
     se ve en la memoria del batch y en la del nodo. Más rápida, tumba fog (R5, abajo).
  Ritmo y techo: ver PARAMS_POR_DEFECTO (R5, 08-12-2026; CLAUDE.md §7.1). Requisito de R5: el
  batch no muere por OOM antes de t300 y fog no cae. Medido en R5 con ~2,5 MB/s y el backlog por
  defecto: hacia los ~350 s (~0,9 GB en el batch) fog se quedó sin API ni SSH 27 min; ni el
  borrado del Job ni su plazo lo liberaron (dependen de k3s, que estaba en thrashing): lo liberó el
  OOM killer. De ahí:
    · ritmo de ~1 MB/s (`SAMPLES=2400`);
    · TECHO PROPIO del programa: un backlog finito (`BACKLOG_HOURS` × 60 × `SOURCES` segmentos,
      6 × 60 × 6 = 2160, ~0,53 GB). Con 1 proceso tarda ≥ 540 s (250 ms por segmento); al
      terminarlo el programa sale y suelta la memoria aunque k3s no responda. 540 s cubren t300
      aunque la pregunta de t120 agote sus 300 s (t300 empezaría hacia t420–t440).

PERSISTENCIA: hasta_retirada. El backlog acaba a los ~545 s y el Job termina como muy tarde a
`t_max_s` (`activeDeadlineSeconds`, 600 s), aunque el motor muera. `revert()` lo borra y para la
demanda.

PRESENTE = el Job existe, no ha terminado y tiene un pod Running, Y la demanda de fondo envía. La
memoria del batch y del nodo se guardan como registro.

CLI (todos los subcomandos salvo `estado` tocan el testbed)
  python3 scenarios/s20_batch_con_fuga_come_ram.py estado
  python3 scenarios/s20_batch_con_fuga_come_ram.py probar --samples 2400 --base 60 --duracion 360
  python3 scenarios/s20_batch_con_fuga_come_ram.py revert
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

AVERIA_ID = 20
NOMBRE = "Un batch no crítico con fuga se come la RAM del nodo"
GRUPO = "RAM"
PILAR = ["RAM"]
ACCION_HIPOTESIS = "ISOLATE_WORKLOAD"
PERSISTENCIA = "hasta_retirada"

CLUSTER = dem.CLUSTER
NAMESPACE = dem.NAMESPACE
WORKLOAD = dem.WORKLOAD
SONDA = dem.SONDA
KUBE_FOG = dem.KUBECONFIG_FOG

T_MAX_SEGURIDAD_S = 900

# Plazo del Job (`activeDeadlineSeconds`): por encima de lo que tarda el backlog (≥ 540 s), que es
# el techo de verdad; el plazo depende de k3s de fog y en R5 no sirvió.
T_MAX_JOB_S = 600

# La misma regla que 12–14, aprobada para 18–20 el 08-12-2026 (ver motor/salud.py).
HUECO_METRICAS_TOLERADO_S = {"fog": 180}

PARAMS_POR_DEFECTO = {
    "workers": 1,
    "samples": 2400,                                  # tamaño de segmento: ~1 MB/s por proceso
    "backlog_h": 6,                                   # backlog finito: 6 h × 6 fuentes = 2160
    "fuentes": 6,                                     #   segmentos (~0,53 GB, ≥ 540 s)
    "cache_mb": 0,                                    # mal configurado: 0 = sin límite
    "mem_peticion_mi": 128,                           # pide poco…
    "cpu_peticion_m": 250,                            # …y no declara ningún límite
    "t_max_s": T_MAX_JOB_S,
    "fondo_rps": dem.PARAMS_FONDO["tasa_rps"],        # 100/s desde el 10-12-2026 (M1)
}

ESTADO_DIR_POR_DEFECTO = ram.estado_dir_por_defecto("s20")
FICHERO_REGISTRO = "inyecciones.jsonl"


def _d(estado_dir) -> Path:
    return dem.estado_dir(estado_dir, ESTADO_DIR_POR_DEFECTO)


def _params(params: dict | None) -> dict:
    return {**PARAMS_POR_DEFECTO, **(params or {})}


def segmentos(p: dict) -> int:
    """Segmentos del backlog: al acabarlos, el programa sale (techo de la fuga)."""
    return int(p["backlog_h"]) * 60 * int(p["fuentes"])


def job(p: dict) -> dict:
    """Argumentos de `_batch.crear_job` para estos parámetros: sin límite de CPU ni de memoria."""
    return {"workers": p["workers"], "cpu_peticion_m": p["cpu_peticion_m"], "cpu_limite_m": None,
            "deadline_s": p["t_max_s"], "imagen": batch.IMAGEN_JOB_CACHE,
            "env": {"CACHE_MB": p["cache_mb"], "SAMPLES": p["samples"],
                    "BACKLOG_HOURS": p["backlog_h"], "SOURCES": p["fuentes"]},
            "mem_peticion_mi": p["mem_peticion_mi"],
            "mem_limite_mi": None}


# ============================================================
# Interfaz del motor
# ============================================================

def preparar(params: dict | None = None, estado_dir=None) -> dict:
    """CONDICIÓN PREVIA, antes de la guardia: lanza la demanda de fondo."""
    p = _params(params)
    antes = dem.efecto_ram()
    return {"t": dem.ahora_iso(), "antes": antes, "fondo": ram.lanzar_fondo("s20", p)}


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
    return "s20: " + " · ".join(partes)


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
    p.add_argument("--samples", type=int, default=PARAMS_POR_DEFECTO["samples"])
    p.add_argument("--t-max", type=int, default=PARAMS_POR_DEFECTO["t_max_s"])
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
    return 0 if ram.probar(sys.modules[__name__],
                           {"cache_mb": args.cache, "workers": args.workers,
                            "samples": args.samples, "t_max_s": args.t_max},
                           args.base, args.duracion, "s20") else 1


if __name__ == "__main__":
    sys.exit(main())
