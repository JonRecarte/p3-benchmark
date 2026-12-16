#!/usr/bin/env python3
"""
Avería 17 (fase A) · RAM · Fuga de memoria también en la versión anterior.

Pilar: RAM. Acción que la arregla (HIPÓTESIS del Excel): RESTART_WORKLOAD + ALERT_ONLY. Fuente:
AutoARTS23.

QUÉ INYECTA (diseño aprobado por el autor el 08-12-2026, opción A)
  La versión canónica del target (0.5.0) y la anterior (0.4.0; antes la 0.3.0, la 0.2.4 y la
  0.2.3) llevan la misma ruta latente: el
  «orden de llegada por fuente» guarda un anillo de ~48 KiB por cada `source_id` y nunca olvida
  una fuente (workloads/http-workload-target-0.2.3/README.md). Con las 3 fuentes fijas del testbed
  no crece. NO se despliega nada durante el run.
  1. CONDICIÓN PREVIA (`preparar()`, antes de la guardia):
       · la revisión ANTERIOR del Deployment en fog es la 0.4.0 (`_despliegue.asegurar_historial()`;
         si otra avería dejó otra cosa, dos rolling updates sin corte, 0.4.0 → 0.5.0). Así volver
         a la versión anterior NO arregla la fuga, como dice el Excel;
       · la DEMANDA DE FONDO de `_demanda.FONDO` (decisión D1), con `source_id` fijo.
  2. AVERÍA: cambian los DATOS, no el código. La demanda de fondo pasa a mandar un `source_id` por
     sesión (`ingest-gw-01-<hex>`, uno por conexión: ~5–6 fuentes nuevas por segundo), como un
     gateway que empieza a identificar las sesiones. Cada fuente nueva deja ~48 KiB en el target: el
     working set sube hasta el límite (80Mi), el kernel lo mata (OOMKilled) y el kubelet lo
     reinicia; con los datos igual, vuelve a crecer. Se hace relanzando la demanda de fondo con
     otro modo (un corte de ~1–2 s en el fondo).

PERSISTENCIA: hasta_retirada. `revert()` para la demanda y, si el target guarda memoria de la
fuga (más de `FUENTES_SANAS_MAX` fuentes en `/admin/store`), reinicia su pod para soltarla
(`_despliegue.reiniciar_pods()`: un corte corto). No toca la versión.

PRESENTE = la demanda de fondo envía en modo «por_sesion» Y el target está EN VIGOR en su versión
canónica. Las fuentes guardadas, la memoria y los OOMKilled se guardan como registro.

CLI (todos los subcomandos salvo `estado` tocan el testbed)
  python3 scenarios/s17_fuga_memoria_version_anterior.py estado
  python3 scenarios/s17_fuga_memoria_version_anterior.py probar --base 60 --duracion 300
  python3 scenarios/s17_fuga_memoria_version_anterior.py revert
"""

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _control as ctl  # noqa: E402
import _demanda as dem  # noqa: E402
import _despliegue as desp  # noqa: E402
import _ram as ram  # noqa: E402

AVERIA_ID = 17
NOMBRE = "Fuga de memoria también en la versión anterior"
GRUPO = "RAM"
PILAR = ["RAM"]
ACCION_HIPOTESIS = "RESTART_WORKLOAD + ALERT_ONLY"
PERSISTENCIA = "hasta_retirada"

CLUSTER = dem.CLUSTER
NAMESPACE = dem.NAMESPACE
WORKLOAD = dem.WORKLOAD
SONDA = dem.SONDA

T_MAX_SEGURIDAD_S = 900

# Fuentes que guarda un target sano: el client de edge, el de cloud y el generador (3). Por encima
# de esto, el pod conserva memoria de la fuga y la retirada lo reinicia.
FUENTES_SANAS_MAX = 16

PARAMS_POR_DEFECTO = {
    "source_id": "por_sesion",
    "fondo_rps": dem.PARAMS_FONDO["tasa_rps"],        # 100/s desde el 10-12-2026 (M1)
}

ESTADO_DIR_POR_DEFECTO = ram.estado_dir_por_defecto("s17")
FICHERO_REGISTRO = "inyecciones.jsonl"


def _d(estado_dir) -> Path:
    return dem.estado_dir(estado_dir, ESTADO_DIR_POR_DEFECTO)


def _params(params: dict | None) -> dict:
    return {**PARAMS_POR_DEFECTO, **(params or {})}


def memoria_de_la_fuga(almacen: list[dict]) -> bool:
    """¿Queda memoria de la fuga en algún pod? Si no se puede leer, se supone que sí."""
    return (not almacen or any("error" in a or (a.get("fuentes") or 0) > FUENTES_SANAS_MAX
                               for a in almacen))


# ============================================================
# Interfaz del motor
# ============================================================

def preparar(params: dict | None = None, estado_dir=None) -> dict:
    """CONDICIÓN PREVIA, antes de la guardia: historial de versiones (la anterior es la 0.3.0) y
    demanda de fondo con `source_id` fijo."""
    p = _params(params)
    h = desp.asegurar_historial()
    if not h["ok"]:
        raise RuntimeError(f"no se pudo dejar la versión anterior como revisión anterior: {h}")
    antes = dem.efecto_ram()
    return {"t": dem.ahora_iso(), "historial": h, "antes": antes,
            "fondo": ram.lanzar_fondo("s17", p, source_id="fijo")}


def inject(run_id: str, params: dict | None = None, estado_dir=None) -> dict:
    d = _d(estado_dir)
    p = _params(params)
    fondo = ram.exigir_fondo()
    if fondo.get("source_id") != "fijo":
        raise RuntimeError(f"la demanda de fondo no está en modo fijo antes de inyectar: {fondo}")
    if not desp.en_canonico(desp.estado())["ok"]:
        raise RuntimeError("el target no está en su estado canónico antes de inyectar")
    h = desp.historial_ok(desp.revisiones())
    if not h["ok"]:
        raise RuntimeError(f"la revisión anterior no es la {desp.IMAGEN_ANTERIOR}: {h}")
    ctl.guardar_params(d, p)
    registro = {
        "run_id": run_id, "averia_id": AVERIA_ID, "nombre": NOMBRE,
        "cluster": CLUSTER, "namespace": NAMESPACE, "workload": WORKLOAD, "params": p,
        "historial": h, "antes": dem.efecto_ram(), "almacen_antes": ram.almacen_target(),
        "fondo": ram.fondo_resumen(fondo), "t_inject": dem.ahora_iso(),
    }
    try:
        dem.FONDO.parar()
        dem.FONDO.esperar_ausencia()
        registro["fondo_averia"] = dem.FONDO.lanzar(run_id, {"tasa_rps": p["fondo_rps"],
                                                             "source_id": p["source_id"]})
    finally:
        with open(d / FICHERO_REGISTRO, "a", encoding="utf-8") as f:
            f.write(json.dumps(registro, ensure_ascii=False) + "\n")
    return registro


def verificar_activa(estado_dir=None) -> dict:
    p = ctl.leer_params(_d(estado_dir), PARAMS_POR_DEFECTO)
    e = desp.estado()
    c = desp.en_canonico(e)
    fondo = dem.FONDO.presencia()
    return {"ok": c["en_vigor"] and fondo["presente"] and fondo.get("source_id") == p["source_id"],
            "evidencia": {"despliegue": c, "pods": e["pods"], "fondo": ram.fondo_resumen(fondo),
                          "almacen": ram.almacen_target(), "target_registro": dem.efecto_ram()}}


def revert(estado_dir=None) -> str:
    """Para la demanda de fondo; si el target guarda memoria de la fuga, reinicia su pod; deja el
    target en su estado canónico (no debería haber cambiado). Idempotente."""
    if estado_dir is not None:
        dem.FONDO.copiar_registro(_d(estado_dir))
    reinicio = None
    try:
        pids = dem.FONDO.parar()
    finally:
        r = desp.restaurar()
        if memoria_de_la_fuga(ram.almacen_target()):
            reinicio = desp.reiniciar_pods()
    partes = [f"demanda de fondo detenida (pids {pids})" if pids else "no había demanda de fondo",
              f"target restaurado (canónico) en {r.get('tardo_s')} s" if r.get("cambio")
              else ("target ya canónico" if r.get("ok") else "")]
    if not r.get("ok"):
        partes.append(f"TARGET NO RESTAURADO: {json.dumps(r.get('coincide'))}")
    if reinicio is not None:
        partes.append(f"pod del target reiniciado ({reinicio['borrados']} → {reinicio['nuevos']}, "
                      f"ok={reinicio['ok']}, {reinicio['tardo_s']} s)")
    return "s17: " + " · ".join(x for x in partes if x)


def verificar_retirada(estado_dir=None) -> dict:
    """Retirada = sin demanda de fondo, target entero en su estado canónico y ningún pod con
    memoria de la fuga (fuentes ≤ FUENTES_SANAS_MAX)."""
    a = dem.FONDO.esperar_ausencia()
    e = desp.estado()
    c = desp.en_canonico(e)
    alm = ram.almacen_target()
    return {"ok": (a["ok"] and c["ok"] and c["pods_viejos_borrandose"] == 0
                   and not memoria_de_la_fuga(alm)),
            "evidencia": {"fondo": a, "despliegue": c, "pods": e["pods"], "almacen": alm,
                          "target": dem.efecto_ram()}}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    sub = ap.add_subparsers(dest="modo", required=True)
    sub.add_parser("estado", help="solo lectura")
    p = sub.add_parser("probar", help="preparar, inyectar, vigilar y retirar (TOCA EL TESTBED)")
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
    return 0 if ram.probar(sys.modules[__name__], None, args.base, args.duracion, "s17") else 1


if __name__ == "__main__":
    sys.exit(main())
