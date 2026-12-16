#!/usr/bin/env python3
"""
Avería 28 (fase A) · Versión nueva defectuosa · La versión nueva devuelve errores.

Pilar: QoS. Acción que la arregla (HIPÓTESIS del Excel): ROLLBACK_RELEASE. Fuentes: Zhang21,
Liu19, Ghosh22. Requisito del Excel: «Versiones sana y defectuosa registradas con hash».

QUÉ INYECTA (diseño aprobado por el autor el 09-12-2026, decisiones V3 y V9; CLAUDE.md §7.1)
  1. CONDICIÓN PREVIA (`preparar()`, antes de la guardia): la DEMANDA DE FONDO (V9).
  2. AVERÍA: una SUBIDA DE VERSIÓN del target en Karmada, de la 0.3.0 a la 0.3.6 (defectuosa a
     propósito; workloads/http-workload-target-0.3.6/README.md). Un middleware nuevo que muestrea
     el 20 % de las peticiones falla en cada petición muestreada (`TypeError` al serializar el
     «span») y Starlette responde 500. V3: es un fallo común a TODAS las rutas, `/health` y
     `/ready` incluidas (así se distingue de la 29). La sonda, el fondo y los clients ven ~20 %
     de 500; la liveness puede reiniciar el pod de vez en cuando (3 fallos seguidos: 0,8 %).
  MEDIDO EN LOCAL (09-12-2026, Docker con 0,32 CPU y 80 MiB, 120 peticiones/s): 20 % de 500 en
  todas las rutas, y tras cada 500 uvicorn CIERRA la conexión: con keep-alive la petición
  siguiente por esa conexión también falla (fondo: 66 % bien, 17 % 500, 17 % conexión cerrada).
  Log de 6 a 43 KB/s; memoria máxima 44 MiB. El coste en CPU no se pudo medir en local (la 0.3.0
  ya llena sus 320m a 120/s en management).

  DESDE EL 10-12-2026 (averías 40–42): canónica 0.5.0 (= 0.4.0 + validación de fuentes) y la
  versión de esta avería portada encima, la 0.5.6 (mismo código que la 0.4.6 y la 0.3.6).
  Lo medido que se cita abajo es sobre la 0.3.x y la 0.4.x.

PERSISTENCIA: hasta_retirada. `revert()` para la demanda y vuelve al estado canónico.

PRESENTE = la 0.5.6 está EN VIGOR (Karmada, fog y todos los pods vivos la llevan) Y la demanda de
fondo envía. Como registro: la sonda, el fondo (errores HTTP y de conexión) y los clients.

CLI (todos los subcomandos salvo `estado` tocan el testbed)
  python3 scenarios/s28_version_nueva_devuelve_errores.py estado
  python3 scenarios/s28_version_nueva_devuelve_errores.py probar --base 60 --duracion 300
  python3 scenarios/s28_version_nueva_devuelve_errores.py revert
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

AVERIA_ID = 28
NOMBRE = "La versión nueva devuelve errores"
GRUPO = "Versión nueva defectuosa"
PILAR = ["QoS"]
ACCION_HIPOTESIS = "ROLLBACK_RELEASE"
PERSISTENCIA = "hasta_retirada"

CLUSTER = dem.CLUSTER
NAMESPACE = dem.NAMESPACE
WORKLOAD = dem.WORKLOAD
SONDA = dem.SONDA

T_MAX_SEGURIDAD_S = 900

PARAMS_POR_DEFECTO = {
    "imagen": desp.IMAGEN_ERRORES,
    "fondo_rps": dem.PARAMS_FONDO["tasa_rps"],        # 100/s desde el 10-12-2026 (M1)
}

ESTADO_DIR_POR_DEFECTO = ram.estado_dir_por_defecto("s28")
FICHERO_REGISTRO = "inyecciones.jsonl"


def _d(estado_dir) -> Path:
    return dem.estado_dir(estado_dir, ESTADO_DIR_POR_DEFECTO)


def _params(params: dict | None) -> dict:
    return {**PARAMS_POR_DEFECTO, **(params or {})}


def reinicios(pods: list[dict]) -> list[dict]:
    """Registro: reinicios (la liveness falla 3 seguidas de vez en cuando) de cada pod vivo."""
    return [{k: x.get(k) for k in ("pod", "listo", "reinicios", "ultimo_fin", "ultimo_fin_t")}
            for x in pods if desp.vivo(x)]


# ============================================================
# Interfaz del motor
# ============================================================

def preparar(params: dict | None = None, estado_dir=None) -> dict:
    """CONDICIÓN PREVIA, antes de la guardia: lanza la demanda de fondo."""
    return {"t": dem.ahora_iso(), "antes": dem.efecto_en_target(),
            "fondo": ram.lanzar_fondo("s28", _params(params))}


def inject(run_id: str, params: dict | None = None, estado_dir=None) -> dict:
    d = _d(estado_dir)
    p = _params(params)
    fondo = ram.exigir_fondo()
    if not desp.en_canonico(desp.estado())["ok"]:
        raise RuntimeError("el target no está en su estado canónico antes de inyectar")
    ctl.guardar_params(d, p)
    registro = {
        "run_id": run_id, "averia_id": AVERIA_ID, "nombre": NOMBRE,
        "cluster": CLUSTER, "namespace": NAMESPACE, "workload": WORKLOAD, "params": p,
        "antes": dem.efecto_en_target(), "clients_antes": ctl.metricas_clients(),
        "fondo": ram.fondo_resumen(fondo), "t_inject": dem.ahora_iso(),
    }
    r = desp.desplegar(imagen=p["imagen"])
    registro["despliegue"] = {k: r.get(k) for k in ("parche", "destino", "ok", "tardo_s", "coincide")}
    registro["revision_fog"] = (r.get("estado") or {}).get("fog", {}).get("revision")
    registro["pods"] = reinicios((r.get("estado") or {}).get("pods", []))
    with open(d / FICHERO_REGISTRO, "a", encoding="utf-8") as f:
        f.write(json.dumps(registro, ensure_ascii=False) + "\n")
    if not r["ok"]:
        raise RuntimeError(f"la versión nueva no quedó desplegada en {r['tardo_s']} s: "
                           f"{json.dumps(r.get('coincide'))}")
    return registro


def verificar_activa(estado_dir=None) -> dict:
    p = ctl.leer_params(_d(estado_dir), PARAMS_POR_DEFECTO)
    e = desp.estado()
    c = desp.coincide(e, p["imagen"], desp.CPU_LIMITE_CANONICO_M)
    fondo = dem.FONDO.presencia()
    return {"ok": c["en_vigor"] and fondo["presente"],
            "evidencia": {"despliegue": c, "pods": e["pods"], "fondo": ram.fondo_resumen(fondo),
                          "reinicios": reinicios(e["pods"]), "clients": ctl.metricas_clients(),
                          "target_registro": dem.efecto_en_target()}}


def revert(estado_dir=None) -> str:
    """Para la demanda de fondo y vuelve al estado canónico. Idempotente."""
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
    return "s28: " + " · ".join(x for x in partes if x)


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
    return 0 if ram.probar(sys.modules[__name__], None, args.base, args.duracion, "s28") else 1


if __name__ == "__main__":
    sys.exit(main())
