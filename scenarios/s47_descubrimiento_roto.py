#!/usr/bin/env python3
"""
Avería 47 (fase A) · Red · Descubrimiento de servicios roto.

Pilar: QoS. Acción que la arregla (HIPÓTESIS del Excel): ALERT_ONLY. Fuentes: Mutiny24; P1 (S9).

QUÉ INYECTA (diseño aprobado por el autor el 11-12-2026, decisión R4, opción A; CLAUDE.md §7.1,
«Averías 43–49»)
  Se borra el ServiceExport del target en fog, como P0 (`evaluation/scenarios/s9_dns_break.py`) y
  como pasó de verdad tras la caída de fog del 24-08-2026. El ServiceExport NO lo gestiona Karmada
  (se aplica directamente en el miembro; P0 `evaluation/common.py`). Lighthouse deja de publicar
  el target: el nombre `http-workload-target.p0-app.svc.clusterset.local` deja de resolver en
  todos los clusters. El target sigue sano (pod, Service y ClusterIP intactos), pero nadie que
  entre por el nombre multicluster lo encuentra: las dos sondas, el client de cloud y la pasarela
  TLS (cuyo destino es ese nombre: el camino de edge se rompe en el SEGUNDO salto). El
  ServiceExport de la pasarela no se toca.

PERSISTENCIA: hasta_retirada. Retirada = volver a aplicar el ServiceExport en fog (el mismo
manifiesto mínimo que P0) y esperar a que el broker publique el ClusterIP VIGENTE del Service de
fog y solo ese (la comprobación de P0 tras el 17-08-2026: un ServiceExport recreado puede dejar
publicada una IP rancia), a que el nombre resuelva a esa IP en el DNS de Lighthouse y a las dos
sondas con la QoS del portón (plazo `PLAZO_VUELTA_S`).

PRESENTE = sin ServiceExport del target en fog y el broker sin publicar el target. Sin demanda de
fondo.

Lo que se mide en R38: cuánto tarda Lighthouse en retirar el nombre (DNS y ServiceImports), qué
ven sondas, clients y pasarela, y cuánto tarda en volver.

CLI (todos los subcomandos salvo `estado` tocan el testbed)
  python3 scenarios/s47_descubrimiento_roto.py estado
  python3 scenarios/s47_descubrimiento_roto.py probar --base 60 --observar 300
  python3 scenarios/s47_descubrimiento_roto.py revert
"""

import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _control as ctl  # noqa: E402
import _demanda as dem  # noqa: E402
import _red as red  # noqa: E402

AVERIA_ID = 47
NOMBRE = "Descubrimiento de servicios roto"
GRUPO = "Red"
PILAR = ["QoS"]
ACCION_HIPOTESIS = "ALERT_ONLY"
PERSISTENCIA = "hasta_retirada"

CLUSTER = dem.CLUSTER
NAMESPACE = dem.NAMESPACE
WORKLOAD = dem.WORKLOAD
SERVICIO = dem.SERVICE
SONDA = dem.SONDA

T_MAX_SEGURIDAD_S = 900
PLAZO_EFECTO_S = 90                              # el broker tiene que dejar de publicarlo
PLAZO_VUELTA_S = 300

PARAMS_POR_DEFECTO = {}

ESTADO_DIR_POR_DEFECTO = red.estado_dir_por_defecto("s47")
FICHERO_REGISTRO = "inyecciones.jsonl"
FICHERO_VUELTA = "vuelta.json"


def _d(estado_dir) -> Path:
    return dem.estado_dir(estado_dir, ESTADO_DIR_POR_DEFECTO)


def _params(params: dict | None) -> dict:
    p = {**PARAMS_POR_DEFECTO, **(params or {})}
    sobran = set(p) - set(PARAMS_POR_DEFECTO)
    if sobran:
        raise ValueError(f"parámetros desconocidos: {sorted(sobran)}")
    return p


def descubrimiento() -> dict:
    """ServiceExports en fog, lo que publica el broker, el ClusterIP real y lo que resuelve el DNS
    de Lighthouse de management. Solo lectura."""
    return {"service_exports_fog": red.service_exports(CLUSTER),
            "publicado": red.publicado(SERVICIO), "cluster_ip_fog": red.cluster_ip(CLUSTER, SERVICIO),
            "dns": red.resuelve(SERVICIO)}


def lectura() -> dict:
    return {**red.registro_efecto(), **descubrimiento()}


def _roto(d: dict) -> bool:
    se = d.get("service_exports_fog")
    return se is not None and SERVICIO not in se and d.get("publicado") == {}


def _esperar_efecto(plazo_s: float = PLAZO_EFECTO_S, cada_s: float = 3) -> dict:
    t0, d = time.monotonic(), {}
    while time.monotonic() - t0 < plazo_s:
        d = descubrimiento()
        if _roto(d):
            return {"ok": True, "t_s": round(time.monotonic() - t0, 1), "descubrimiento": d}
        time.sleep(cada_s)
    return {"ok": False, "t_s": round(time.monotonic() - t0, 1), "descubrimiento": d}


def vuelta() -> dict:
    """Publicado el ClusterIP vigente de fog (solo desde fog), el nombre resuelve a él y las dos
    sondas tienen la QoS del portón."""
    c = red.clusterset_sano(CLUSTER, SERVICIO)
    dns = red.resuelve(SERVICIO)
    s = red.sondas_sanas()
    se = red.service_exports(CLUSTER)
    ok = (c["ok"] and se is not None and SERVICIO in se and dns == [c["real"]] and s["ok"])
    return {"ok": ok, "clusterset": c, "service_exports_fog": se, "dns": dns,
            "sondas": s["sondas"]}


# ============================================================
# Interfaz del motor
# ============================================================

def inject(run_id: str, params: dict | None = None, estado_dir=None) -> dict:
    d = _d(estado_dir)
    p = _params(params)
    antes = descubrimiento()
    c = red.clusterset_sano(CLUSTER, SERVICIO)
    if not c["ok"] or SERVICIO not in (antes["service_exports_fog"] or []):
        raise RuntimeError(f"el descubrimiento del target no está sano antes de inyectar: "
                           f"{json.dumps({**antes, 'clusterset': c}, default=str)}")
    ctl.guardar_params(d, p)
    registro = {"run_id": run_id, "averia_id": AVERIA_ID, "nombre": NOMBRE, "cluster": CLUSTER,
                "params": p, "descubrimiento_antes": antes, "antes": red.registro_efecto(),
                "t_inject": red.ahora_iso()}
    try:
        b = red.borrar_service_export(CLUSTER, SERVICIO)
        registro["borrado"] = b
        if not b["ok"]:
            raise RuntimeError(f"no se pudo borrar el ServiceExport del target: {json.dumps(b)}")
        registro["efecto"] = _esperar_efecto()
        if not registro["efecto"]["ok"]:
            registro["deshacer"] = red.aplicar_service_export(CLUSTER, SERVICIO)
            raise RuntimeError(f"el broker sigue publicando el target {PLAZO_EFECTO_S} s después "
                               "de borrar su ServiceExport: deshecho")
    finally:
        with open(d / FICHERO_REGISTRO, "a", encoding="utf-8") as f:
            f.write(json.dumps(registro, ensure_ascii=False, default=str) + "\n")
    return registro


def verificar_activa(estado_dir=None) -> dict:
    lec = lectura()
    return {"ok": _roto(lec), "evidencia": lec}


def revert(estado_dir=None) -> str:
    """Vuelve a aplicar el ServiceExport del target en fog (idempotente) y espera a que se
    publique la IP vigente y las sondas vuelvan."""
    a = red.aplicar_service_export(CLUSTER, SERVICIO)
    if not a["ok"]:
        raise RuntimeError(f"s47: no se pudo aplicar el ServiceExport del target: {json.dumps(a)}")
    v = red.esperar(vuelta, PLAZO_VUELTA_S, cada_s=5)
    if estado_dir is not None:
        (_d(estado_dir) / FICHERO_VUELTA).write_text(
            json.dumps(v, ensure_ascii=False, default=str), encoding="utf-8")
    return (f"s47: ServiceExport del target aplicado ({a['salida']}) · "
            + (f"descubrimiento de vuelta en {v['t_s']} s" if v["ok"] else
               f"NO HA VUELTO en {v['t_s']} s: {json.dumps(v['ultima'], default=str)[:500]}"))


def verificar_retirada(estado_dir=None) -> dict:
    v = red.esperar(vuelta, 60, cada_s=5)
    return {"ok": v["ok"], "evidencia": v}


# ============================================================
# Prueba (TOCA EL TESTBED)
# ============================================================

def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    sub = ap.add_subparsers(dest="modo", required=True)
    sub.add_parser("estado", help="solo lectura")
    p = sub.add_parser("probar", help="romper el descubrimiento y observar (TOCA EL TESTBED)")
    p.add_argument("--base", type=int, default=60)
    p.add_argument("--observar", type=int, default=300)
    sub.add_parser("revert", help="retirar (TOCA EL TESTBED)")
    args = ap.parse_args(argv)
    if args.modo == "estado":
        print(json.dumps({**lectura(), "vuelta": vuelta()}, ensure_ascii=False, indent=2,
                         default=str))
        return 0
    if args.modo == "revert":
        print(revert())
        res = verificar_retirada()
        print(json.dumps(res, ensure_ascii=False, indent=2, default=str))
        return 0 if res["ok"] else 1
    return 0 if red.probar(sys.modules[__name__], None, args.base, args.observar) else 1


if __name__ == "__main__":
    sys.exit(main())
