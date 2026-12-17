#!/usr/bin/env python3
"""
Avería 24 (fase A) · Disco · Un batch no crítico satura la E/S de disco del nodo.

Pilar: Disco. Acción que la arregla (HIPÓTESIS del Excel): ISOLATE_WORKLOAD (batch). Fuentes:
FailSlow18, CPI2-13. Requisitos del Excel: «Target con E/S de disco por petición; batch
configurable».

QUÉ INYECTA (diseño aprobado por el autor el 08-12-2026; CLAUDE.md §7.1)
  1. CONDICIÓN PREVIA (`preparar()`, antes de la guardia): la DEMANDA DE FONDO (`_disco`).
  2. AVERÍA: el Job `p0-demo/telemetry-compactor` en fog con la imagen 1.7.0
     (workloads/telemetry-compactor-1.7.0): su caché de segmentos VA A DISCO (`SPILL_DIR` en un
     `emptyDir` con tope de tamaño) y la fusiona sin parar, con E/S directa; cada fusión
     REESCRIBE el rollup acumulado entero (hasta `rollup_mb`), así que la E/S no depende de la CPU
     del batch. Mal configurado:
     `IO_LIMIT_MBS=0` (sin tope de E/S) y `workers` procesos. Kubernetes no limita la E/S de un
     pod: satura el disco de fog y el registro del target (los eventos de los clients esperan a
     su `fdatasync`) se ralentiza. Las escrituras se atribuyen al pod del batch en cAdvisor
     (`container_fs_writes_bytes_total`), a diferencia de la 23. PriorityClass baja, como 13/14.
     Termina solo con `activeDeadlineSeconds`.
  RIESGO: el disco de fog es también el de su swap y el de k3s (CLAUDE.md §7.1).
  ESCALERA R9 (08-12-2026, 240 s por paso, con el fondo y vigía; 2 procesos, 1000m): con
  IO_LIMIT_MBS 10, el disco de fog va al 14 %; con 30 y SIN TOPE, igual: 18–27 % (escritura
  26–35 MB/s + lectura 12–18 MB/s), sonda 88–98 %, fondo sin timeouts, lote del registro normal.
  Con la 1.6.0 la E/S del batch la limitaba su CPU y no saturaba el disco (R8: ~220 MB/s): el
  autor la sacó de las campañas (08-12-2026) y se rediseñó con la 1.7.0 (rollup reescrito en cada
  fusión; ~9× de E/S por lo procesado en local con 32/256 MB por proceso). Mismos 1000m y 2
  procesos: sigue sin ser una avería de CPU.
  R9b (08-12-2026, 1.7.0, sin tope, 32/768 MB, 240 s con el fondo y vigía): disco de fog al
  66–87 % (~180 MB/s de lectura + escritura), sonda 43–72 % desde +84 s (en t030 aún 95 %), fog
  entero.

PERSISTENCIA: hasta_retirada. `revert()` borra el Job (y su emptyDir) y para la demanda.

PRESENTE = el Job está en marcha con su pod Running Y la demanda de fondo envía.

CLI (todos los subcomandos salvo `estado` tocan el testbed)
  python3 scenarios/s24_batch_satura_disco.py estado
  python3 scenarios/s24_batch_satura_disco.py probar --workers 2 --base 60 --duracion 300
  python3 scenarios/s24_batch_satura_disco.py revert
"""

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _batch as batch  # noqa: E402
import _control as ctl  # noqa: E402
import _demanda as dem  # noqa: E402
import _disco as disco  # noqa: E402
import _ram as ram  # noqa: E402
import testbed  # noqa: E402

AVERIA_ID = 24
NOMBRE = "Un batch no crítico satura la E/S de disco del nodo"
GRUPO = "Disco"
PILAR = ["Disco"]
ACCION_HIPOTESIS = "ISOLATE_WORKLOAD"
PERSISTENCIA = "hasta_retirada"

CLUSTER = disco.CLUSTER
NAMESPACE = disco.NAMESPACE
WORKLOAD = disco.WORKLOAD
SONDA = dem.SONDA
KUBE = dem.KUBECONFIG_FOG

T_MAX_SEGURIDAD_S = 900
T_MAX_JOB_S = 900

HUECO_METRICAS_TOLERADO_S = {"fog": 180}

IMAGEN = f"{testbed.REGISTRO_IMAGENES}/telemetry-compactor:1.7.0"     # sha256:933d2c7b…
DIR_SPILL = "/scratch"
VOLUMEN_SPILL = "scratch"
TOPE_SPILL = "2Gi"             # emptyDir.sizeLimit: ocupa < 2 × (ROLLUP_MB + SPILL_MB) = 1,6 GB

PARAMS_POR_DEFECTO = {
    "workers": 2,
    "samples": 24000,                                 # segmentos de ~2,5 MB
    "spill_mb": 32,                                   # 16 MB por proceso: fusiones frecuentes
    "rollup_mb": 768,                                 # 384 MB por proceso: lo que se reescribe
    "io_limit_mbs": 0,                                # el fallo de configuración: sin tope
    "cpu_peticion_m": 250,
    "cpu_limite_m": 1000,                             # que no sea una avería de CPU
    "mem_peticion_mi": batch.MEMORIA_JOB_PETICION_MI,
    "mem_limite_mi": batch.MEMORIA_JOB_LIMITE_MI,
    "t_max_s": T_MAX_JOB_S,
    "fondo_rps": dem.PARAMS_FONDO["tasa_rps"],        # 100/s desde el 10-12-2026 (M1)
}

ESTADO_DIR_POR_DEFECTO = disco.estado_dir_por_defecto("s24")
FICHERO_REGISTRO = "inyecciones.jsonl"


def _d(estado_dir) -> Path:
    return dem.estado_dir(estado_dir, ESTADO_DIR_POR_DEFECTO)


def _params(params: dict | None) -> dict:
    return {**PARAMS_POR_DEFECTO, **(params or {})}


def manifiesto(p: dict) -> dict:
    """El Job de `_batch.manifiesto_job` con la 1.7.0, su configuración de volcado y el emptyDir."""
    m = batch.manifiesto_job(
        p["workers"], int(p["cpu_peticion_m"]), p.get("cpu_limite_m"), int(p["t_max_s"]),
        imagen=IMAGEN, mem_peticion_mi=int(p["mem_peticion_mi"]),
        mem_limite_mi=p.get("mem_limite_mi"),
        env={"SPILL_DIR": DIR_SPILL, "SPILL_MB": int(p["spill_mb"]),
             "ROLLUP_MB": int(p["rollup_mb"]),
             "IO_LIMIT_MBS": p["io_limit_mbs"], "SAMPLES": int(p["samples"])})
    spec = m["spec"]["template"]["spec"]
    spec["volumes"] = [{"name": VOLUMEN_SPILL, "emptyDir": {"sizeLimit": TOPE_SPILL}}]
    spec["containers"][0]["volumeMounts"] = [{"name": VOLUMEN_SPILL, "mountPath": DIR_SPILL}]
    return m


def crear_job(p: dict) -> None:
    r = batch.kubectl(KUBE, "create", "-f", "-", entrada=json.dumps(manifiesto(p)))
    if r.returncode != 0:
        raise RuntimeError(f"no se pudo crear el Job {batch.NAMESPACE}/{batch.JOB}: "
                           f"{r.stderr.strip()[:300]}")


# ============================================================
# Interfaz del motor
# ============================================================

def preparar(params: dict | None = None, estado_dir=None) -> dict:
    """CONDICIÓN PREVIA, antes de la guardia: lanza la demanda de fondo."""
    return disco.preparar_fondo("s24", _params(params))


def inject(run_id: str, params: dict | None = None, estado_dir=None) -> dict:
    d = _d(estado_dir)
    p = _params(params)
    fondo = ram.exigir_fondo()
    previo = batch.estado_job(KUBE)
    if "error" in previo or previo.get("existe"):
        raise RuntimeError(f"no se puede inyectar: ya existe el Job o no se lee fog: "
                           f"{json.dumps(previo)}")
    ctl.guardar_params(d, p)
    registro = {
        "run_id": run_id, "averia_id": AVERIA_ID, "nombre": NOMBRE,
        "cluster": CLUSTER, "namespace": NAMESPACE, "workload": WORKLOAD, "params": p,
        "antes": disco.efecto_disco(), "fondo": ram.fondo_resumen(fondo),
        "t_inject": dem.ahora_iso(), "imagen": IMAGEN,
    }
    crear_job(p)
    try:
        registro["job"] = batch.esperar_job_corriendo(KUBE)
    except RuntimeError as e:
        registro["job_error"] = str(e)[:300]
        with open(d / FICHERO_REGISTRO, "a", encoding="utf-8") as f:
            f.write(json.dumps(registro, ensure_ascii=False) + "\n")
        raise
    with open(d / FICHERO_REGISTRO, "a", encoding="utf-8") as f:
        f.write(json.dumps(registro, ensure_ascii=False) + "\n")
    return registro


def verificar_activa(estado_dir=None) -> dict:
    e = batch.estado_job(KUBE)
    fondo = dem.FONDO.presencia()
    return {"ok": batch.job_corriendo(e) and fondo["presente"],
            "evidencia": {"job": e, "fondo": ram.fondo_resumen(fondo),
                          "disco": disco.metricas_disco(), "volumen": disco.journal_target(),
                          "target_registro": dem.efecto_en_target()}}


def revert(estado_dir=None) -> str:
    """Borra el Job (espera a que no quede ningún pod) y para la demanda de fondo. Idempotente."""
    if estado_dir is not None:
        dem.FONDO.copiar_registro(_d(estado_dir))
    try:
        b = batch.borrar_job(KUBE)
    finally:
        pids = dem.FONDO.parar()
    partes = [("Job borrado" if b["habia_job"] else "no había Job")
              + (f" · QUEDAN PODS: {json.dumps(b['pods_restantes'])}" if b["pods_restantes"] else ""),
              f"demanda de fondo detenida (pids {pids})" if pids else "no había demanda de fondo"]
    return "s24: " + " · ".join(partes)


def verificar_retirada(estado_dir=None) -> dict:
    """Retirada = el Job no existe, no queda ningún pod suyo y no hay demanda de fondo."""
    a = dem.FONDO.esperar_ausencia()
    e = batch.estado_job(KUBE)
    return {"ok": a["ok"] and "error" not in e and not e.get("existe") and not e.get("pods"),
            "evidencia": {"fondo": a, "job": e, "target": disco.efecto_disco()}}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    sub = ap.add_subparsers(dest="modo", required=True)
    sub.add_parser("estado", help="solo lectura")
    p = sub.add_parser("probar", help="preparar, inyectar, vigilar y retirar (TOCA EL TESTBED)")
    p.add_argument("--workers", type=int, default=PARAMS_POR_DEFECTO["workers"])
    p.add_argument("--samples", type=int, default=PARAMS_POR_DEFECTO["samples"])
    p.add_argument("--io-limite", type=float, default=PARAMS_POR_DEFECTO["io_limit_mbs"])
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
    return 0 if disco.probar(sys.modules[__name__],
                             {"workers": args.workers, "samples": args.samples,
                              "io_limit_mbs": args.io_limite},
                             args.base, args.duracion, "s24") else 1


if __name__ == "__main__":
    sys.exit(main())
