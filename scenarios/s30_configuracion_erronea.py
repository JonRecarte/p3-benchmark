#!/usr/bin/env python3
"""
Avería 30 (fase A) · Versión nueva defectuosa · Configuración errónea.

Pilar: QoS. Acción que la arregla (HIPÓTESIS del Excel): ROLLBACK_RELEASE. Fuentes: Google-SRE,
Gunawi16, Ghosh22, Yan25, Uptime26, Yin11. Requisito del Excel: «Versiones sana y defectuosa
registradas con hash».

QUÉ INYECTA (diseño aprobado por el autor el 09-12-2026, decisiones V5 y V9; CLAUDE.md §7.1)
  1. CONDICIÓN PREVIA (`preparar()`, antes de la guardia): la DEMANDA DE FONDO (V9).
  2. AVERÍA: un RELEASE SOLO DE CONFIGURACIÓN, con la misma imagen canónica (0.5.0 desde el 10-12-2026; antes 0.4.0 y 0.3.0). V5: la liveness pasa a
     una ruta que la aplicación no tiene (`/healthz`, en vez de `/health`). La readiness (`/ready`)
     sigue bien: el pod nuevo llega a estar listo, el rolling update termina y el viejo se va.
     Después, la liveness recibe 404: con periodo de 10 s y 3 fallos, el kubelet reinicia el
     contenedor a los ~25–35 s de arrancar, una y otra vez, con espera creciente
     (CrashLoopBackOff). Eventos «Liveness probe failed: HTTP probe failed with statuscode: 404».
     Es una revisión nueva del Deployment: `rollout undo` la deshace.
  Sin medir todavía en el testbed (R16).

PERSISTENCIA: hasta_retirada. `revert()` para la demanda y vuelve al estado canónico (la
liveness en `/health`).

PRESENTE = la liveness errónea está EN VIGOR (Karmada, fog y todos los pods vivos la llevan,
estén o no listos) Y la demanda de fondo envía. Los reinicios de los pods se guardan como registro.

CLI (todos los subcomandos salvo `estado` tocan el testbed)
  python3 scenarios/s30_configuracion_erronea.py estado
  python3 scenarios/s30_configuracion_erronea.py probar --ruta /healthz --base 60 --duracion 300
  python3 scenarios/s30_configuracion_erronea.py revert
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

AVERIA_ID = 30
NOMBRE = "Configuración errónea"
GRUPO = "Versión nueva defectuosa"
PILAR = ["QoS"]
ACCION_HIPOTESIS = "ROLLBACK_RELEASE"
PERSISTENCIA = "hasta_retirada"

CLUSTER = dem.CLUSTER
NAMESPACE = dem.NAMESPACE
WORKLOAD = dem.WORKLOAD
SONDA = dem.SONDA

T_MAX_SEGURIDAD_S = 900
T_DESPLIEGUE_S = 240           # el rolling update termina antes del primer reinicio (~25–35 s)

PARAMS_POR_DEFECTO = {
    "liveness_ruta": "/healthz",                      # V5: la app solo tiene /health
    "fondo_rps": dem.PARAMS_FONDO["tasa_rps"],        # 100/s desde el 10-12-2026 (M1)
}

ESTADO_DIR_POR_DEFECTO = ram.estado_dir_por_defecto("s30")
FICHERO_REGISTRO = "inyecciones.jsonl"


def _d(estado_dir) -> Path:
    return dem.estado_dir(estado_dir, ESTADO_DIR_POR_DEFECTO)


def _params(params: dict | None) -> dict:
    return {**PARAMS_POR_DEFECTO, **(params or {})}


def _coincide(e: dict, p: dict) -> dict:
    return desp.coincide(e, desp.IMAGEN_SANA, desp.CPU_LIMITE_CANONICO_M,
                         liveness_ruta=p["liveness_ruta"])


def reinicios(pods: list[dict]) -> list[dict]:
    """Registro: reinicios, último motivo de salida y espera de cada pod vivo."""
    return [{k: x.get(k) for k in ("pod", "fase", "listo", "reinicios", "ultimo_fin",
                                   "ultimo_fin_t", "esperando")}
            for x in pods if desp.vivo(x)]


# ============================================================
# Interfaz del motor
# ============================================================

def preparar(params: dict | None = None, estado_dir=None) -> dict:
    """CONDICIÓN PREVIA, antes de la guardia: lanza la demanda de fondo."""
    return {"t": dem.ahora_iso(), "antes": dem.efecto_en_target(),
            "fondo": ram.lanzar_fondo("s30", _params(params))}


def inject(run_id: str, params: dict | None = None, estado_dir=None) -> dict:
    d = _d(estado_dir)
    p = _params(params)
    if p["liveness_ruta"] == desp.LIVENESS_CANONICA:
        raise ValueError("la ruta de la liveness tiene que ser distinta de la canónica")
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
    registro["parche"] = desp.parchear(liveness_ruta=p["liveness_ruta"])
    r = desp.esperar_en_vigor(lambda e: _coincide(e, p), T_DESPLIEGUE_S)
    registro["despliegue"] = {k: r.get(k) for k in ("ok", "tardo_s", "coincide")}
    registro["revision_fog"] = (r.get("estado") or {}).get("fog", {}).get("revision")
    registro["pods"] = reinicios((r.get("estado") or {}).get("pods", []))
    with open(d / FICHERO_REGISTRO, "a", encoding="utf-8") as f:
        f.write(json.dumps(registro, ensure_ascii=False) + "\n")
    if not r["ok"]:
        raise RuntimeError(f"la configuración nueva no quedó en vigor en {r['tardo_s']} s: "
                           f"{json.dumps(r.get('coincide'))}")
    return registro


def verificar_activa(estado_dir=None) -> dict:
    p = ctl.leer_params(_d(estado_dir), PARAMS_POR_DEFECTO)
    e = desp.estado()
    c = _coincide(e, p)
    fondo = dem.FONDO.presencia()
    return {"ok": c["en_vigor"] and fondo["presente"],
            "evidencia": {"despliegue": c, "pods": e["pods"], "reinicios": reinicios(e["pods"]),
                          "fondo": ram.fondo_resumen(fondo),
                          "target_registro": dem.efecto_en_target()}}


def revert(estado_dir=None) -> str:
    """Para la demanda de fondo y vuelve al estado canónico (liveness en /health). Idempotente."""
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
    return "s30: " + " · ".join(x for x in partes if x)


def verificar_retirada(estado_dir=None) -> dict:
    """Retirada = sin demanda de fondo y el target entero en su estado canónico."""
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
    p.add_argument("--ruta", default=PARAMS_POR_DEFECTO["liveness_ruta"])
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
    return 0 if ram.probar(sys.modules[__name__], {"liveness_ruta": args.ruta}, args.base,
                           args.duracion, "s30") else 1


if __name__ == "__main__":
    sys.exit(main())
