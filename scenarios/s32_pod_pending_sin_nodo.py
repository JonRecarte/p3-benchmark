#!/usr/bin/env python3
"""
Avería 32 (fase A) · Versión nueva defectuosa · Pod en Pending: pide algo que ningún nodo cumple.

Pilar: QoS. Acción que la arregla (HIPÓTESIS del Excel): ROLLBACK_RELEASE. Fuente: Mutiny24.
Requisito del Excel: «Versiones sana y defectuosa registradas con hash».

QUÉ INYECTA (diseño aprobado por el autor el 09-12-2026, decisiones V7 y V9; CLAUDE.md §7.1)
  1. CONDICIÓN PREVIA (`preparar()`, antes de la guardia): la DEMANDA DE FONDO (V9).
  2. AVERÍA: un release añade al target un `nodeSelector` que ningún nodo de fog cumple:
     `node-role.kubernetes.io/worker: "true"` (el nodo de fog solo tiene el rol control-plane;
     leído el 09-12-2026), el error típico de un chart pensado para otro cluster. Se hace en
     Karmada. V7: comportamiento por defecto (RollingUpdate con maxSurge 1 / maxUnavailable 0): el
     pod nuevo queda en Pending («didn't match Pod's node affinity/selector»), el rolling update
     se atasca y el pod viejo SIGUE SIRVIENDO. DESVIACIÓN ACEPTADA: la QoS no cae; se registra.
     A los 600 s (`progressDeadlineSeconds`) el Deployment pasa a ProgressDeadlineExceeded.
  RIESGO (sin medir, R18): si el planificador de Karmada tuviera en cuenta el `nodeSelector`, no
  propagaría la plantilla a fog e `inject()` fallaría.

PERSISTENCIA: hasta_retirada. `revert()` para la demanda y vuelve al estado canónico (sin
`nodeSelector`: el pod en Pending se borra y el viejo sigue).

PRESENTE = la plantilla con el `nodeSelector` está en Karmada y en fog (procesada), hay al menos
un pod vivo con ella y todos los que la llevan están en Pending, Y la demanda de fondo envía. Si
el pod viejo sigue sirviendo se guarda como registro.

CLI (todos los subcomandos salvo `estado` tocan el testbed)
  python3 scenarios/s32_pod_pending_sin_nodo.py estado
  python3 scenarios/s32_pod_pending_sin_nodo.py probar --base 60 --duracion 300
  python3 scenarios/s32_pod_pending_sin_nodo.py revert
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

AVERIA_ID = 32
NOMBRE = "Pod en Pending: pide algo que ningún nodo cumple"
GRUPO = "Versión nueva defectuosa"
PILAR = ["QoS"]
ACCION_HIPOTESIS = "ROLLBACK_RELEASE"
PERSISTENCIA = "hasta_retirada"

CLUSTER = dem.CLUSTER
NAMESPACE = dem.NAMESPACE
WORKLOAD = dem.WORKLOAD
SONDA = dem.SONDA

T_MAX_SEGURIDAD_S = 900
T_DESPLIEGUE_S = 120           # Karmada → fog → ReplicaSet nuevo → pod en Pending

PARAMS_POR_DEFECTO = {
    "node_selector": {"node-role.kubernetes.io/worker": "true"},
    "fondo_rps": dem.PARAMS_FONDO["tasa_rps"],        # 100/s desde el 10-12-2026 (M1)
}

ESTADO_DIR_POR_DEFECTO = ram.estado_dir_por_defecto("s32")
FICHERO_REGISTRO = "inyecciones.jsonl"


def _d(estado_dir) -> Path:
    return dem.estado_dir(estado_dir, ESTADO_DIR_POR_DEFECTO)


def _params(params: dict | None) -> dict:
    return {**PARAMS_POR_DEFECTO, **(params or {})}


def pendiente(e: dict, p: dict) -> dict:
    """¿Está la plantilla con el `nodeSelector` en Karmada y en fog, con su(s) pod(s) en Pending?
    `sirviendo` = pods vivos, listos y SIN el `nodeSelector` (el viejo). Mismas claves que
    `coincide()` para `_despliegue.esperar_en_vigor()`."""
    sel = dict(p["node_selector"])
    c = desp.coincide(e, desp.IMAGEN_SANA, desp.CPU_LIMITE_CANONICO_M, node_selector=sel)
    vivos = [x for x in e.get("pods", []) if desp.vivo(x)]
    nuevos = [x for x in vivos if (x.get("node_selector") or {}) == sel]
    pendientes = [x for x in nuevos if x.get("fase") == "Pending"]
    return {"en_vigor": (c["karmada"] and c["fog"] and bool(nuevos)
                         and len(pendientes) == len(nuevos)),
            "karmada": c["karmada"], "fog": c["fog"], "pods_nuevos": len(nuevos),
            "pendientes": len(pendientes),
            "no_planificado": [x.get("no_planificado") for x in pendientes],
            "sirviendo": sum(1 for x in vivos if x not in nuevos and x.get("listo")),
            "pods_viejos_borrandose": 0}


# ============================================================
# Interfaz del motor
# ============================================================

def preparar(params: dict | None = None, estado_dir=None) -> dict:
    """CONDICIÓN PREVIA, antes de la guardia: lanza la demanda de fondo."""
    return {"t": dem.ahora_iso(), "antes": dem.efecto_en_target(),
            "fondo": ram.lanzar_fondo("s32", _params(params))}


def inject(run_id: str, params: dict | None = None, estado_dir=None) -> dict:
    d = _d(estado_dir)
    p = _params(params)
    if not p["node_selector"]:
        raise ValueError("hace falta un nodeSelector")
    fondo = ram.exigir_fondo()
    if not desp.en_canonico(desp.estado())["ok"]:
        raise RuntimeError("el target no está en su estado canónico antes de inyectar")
    ctl.guardar_params(d, p)
    registro = {
        "run_id": run_id, "averia_id": AVERIA_ID, "nombre": NOMBRE,
        "cluster": CLUSTER, "namespace": NAMESPACE, "workload": WORKLOAD, "params": p,
        "antes": dem.efecto_en_target(), "fondo": ram.fondo_resumen(fondo),
        "t_inject": dem.ahora_iso(),
    }
    registro["parche"] = desp.parchear(node_selector=p["node_selector"])
    r = desp.esperar_en_vigor(lambda e: pendiente(e, p), T_DESPLIEGUE_S)
    registro["despliegue"] = {k: r.get(k) for k in ("ok", "tardo_s", "coincide")}
    registro["revision_fog"] = (r.get("estado") or {}).get("fog", {}).get("revision")
    with open(d / FICHERO_REGISTRO, "a", encoding="utf-8") as f:
        f.write(json.dumps(registro, ensure_ascii=False) + "\n")
    if not r["ok"]:
        raise RuntimeError(f"la plantilla nueva no quedó en Pending en {r['tardo_s']} s: "
                           f"{json.dumps(r.get('coincide'))}")
    return registro


def verificar_activa(estado_dir=None) -> dict:
    p = ctl.leer_params(_d(estado_dir), PARAMS_POR_DEFECTO)
    e = desp.estado()
    c = pendiente(e, p)
    fondo = dem.FONDO.presencia()
    return {"ok": c["en_vigor"] and fondo["presente"],
            "evidencia": {"despliegue": c, "pods": e["pods"], "fondo": ram.fondo_resumen(fondo),
                          "target_registro": dem.efecto_en_target()}}


def revert(estado_dir=None) -> str:
    """Para la demanda de fondo y vuelve al estado canónico (sin nodeSelector). Idempotente."""
    if estado_dir is not None:
        dem.FONDO.copiar_registro(_d(estado_dir))
    try:
        pids = dem.FONDO.parar()
    finally:
        r = desp.restaurar()
    partes = [f"demanda de fondo detenida (pids {pids})" if pids else "no había demanda de fondo",
              f"target devuelto al estado canónico en {r.get('tardo_s')} s" if r.get("cambio")
              else ("target ya canónico" if r.get("ok") else "")]
    if not r.get("ok"):
        partes.append(f"TARGET NO RESTAURADO: {json.dumps(r.get('coincide'))}")
    return "s32: " + " · ".join(x for x in partes if x)


def verificar_retirada(estado_dir=None) -> dict:
    """Retirada = sin demanda de fondo y el target entero en su estado canónico (ningún pod vivo
    con el nodeSelector, ninguno borrándose)."""
    a = dem.FONDO.esperar_ausencia()
    e = desp.estado()
    c = desp.en_canonico(e)
    return {"ok": a["ok"] and c["ok"] and c["pods_viejos_borrandose"] == 0,
            "evidencia": {"fondo": a, "despliegue": c, "pods": e["pods"],
                          "target": dem.efecto_en_target()}}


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
    return 0 if ram.probar(sys.modules[__name__], None, args.base, args.duracion, "s32") else 1


if __name__ == "__main__":
    sys.exit(main())
