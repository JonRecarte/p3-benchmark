#!/usr/bin/env python3
"""
Avería 29 (fase A) · Versión nueva defectuosa · Fallo gris en la versión nueva: /health OK, la ruta
principal falla.

Pilar: QoS. Acción que la arregla (HIPÓTESIS del Excel): ROLLBACK_RELEASE. Fuentes: AutoARTS23,
HuangGray17, Lou20. Requisito del Excel: «Versiones sana y defectuosa registradas con hash».

QUÉ INYECTA (diseño aprobado por el autor el 09-12-2026, decisiones V4 y V9; CLAUDE.md §7.1)
  1. CONDICIÓN PREVIA (`preparar()`, antes de la guardia): la DEMANDA DE FONDO (V9).
  2. AVERÍA: una SUBIDA DE VERSIÓN del target en Karmada, de la 0.3.0 a la 0.3.7 (defectuosa a
     propósito; workloads/http-workload-target-0.3.7/README.md). V4: CUELGUE, no 500 (los 500
     con la sonda sana ya los da s21). La 0.3.7 protege el orden por fuente con un candado y, al
     registrar una fuente nueva, lo vuelve a pedir (no es reentrante): todas las `POST /data`
     esperan ~30 s y acaban en 503 (`ORDER_LOCK_TIMEOUT_S`), cuando los clients (2 s) y el fondo
     (2 s) ya se han ido por timeout. `/health` y `/ready` no tocan el candado: sonda al 100 %.
  MEDIDO EN LOCAL (09-12-2026, Docker con 0,32 CPU y 80 MiB, 32 conexiones a 2 s de timeout):
  todas las POST en timeout, /health al 100 %, ~470 peticiones esperando a la vez, memoria de 44 a
  51 MiB y meseta, aviso `ordering lock not acquired in 30s` cada 30 s, sin reinicios.

  DESDE EL 10-12-2026 (averías 40–42): canónica 0.5.0 (= 0.4.0 + validación de fuentes) y la
  versión de esta avería portada encima, la 0.5.7 (mismo código que la 0.4.7 y la 0.3.7).
  Lo medido que se cita abajo es sobre la 0.3.x y la 0.4.x.

PERSISTENCIA: hasta_retirada. `revert()` para la demanda y vuelve al estado canónico.

PRESENTE = la 0.5.7 está EN VIGOR (Karmada, fog y todos los pods vivos la llevan) Y la demanda de
fondo envía (los timeouts cuentan como envíos). Como registro: el candado de cada pod
(`/admin/store` → `ordering`, solo el motor) y las métricas de los dos clients.

CLI (todos los subcomandos salvo `estado` tocan el testbed)
  python3 scenarios/s29_fallo_gris_ruta_principal.py estado
  python3 scenarios/s29_fallo_gris_ruta_principal.py probar --base 60 --duracion 300
  python3 scenarios/s29_fallo_gris_ruta_principal.py revert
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

AVERIA_ID = 29
NOMBRE = "Fallo gris en la versión nueva: /health OK, la ruta principal falla"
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
    "imagen": desp.IMAGEN_CUELGUE,
    "fondo_rps": dem.PARAMS_FONDO["tasa_rps"],        # 100/s desde el 10-12-2026 (M1)
}

ESTADO_DIR_POR_DEFECTO = ram.estado_dir_por_defecto("s29")
FICHERO_REGISTRO = "inyecciones.jsonl"


def _d(estado_dir) -> Path:
    return dem.estado_dir(estado_dir, ESTADO_DIR_POR_DEFECTO)


def _params(params: dict | None) -> dict:
    return {**PARAMS_POR_DEFECTO, **(params or {})}


def candado() -> list[dict]:
    """Registro: peticiones esperando el candado de orden y rechazadas por tiempo, por pod
    (`/admin/store` → `ordering`). Nunca lanza."""
    try:
        return [{"pod": x.get("pod"), "version": x.get("version"), "error": x.get("error"),
                 **{k: (x.get("ordering") or {}).get(k)
                    for k in ("sources", "lock_waiting", "lock_timeouts")}}
                for x in ctl.target_store()]
    except Exception as e:  # noqa: BLE001 — registro
        return [{"error": repr(e)[:200]}]


# ============================================================
# Interfaz del motor
# ============================================================

def preparar(params: dict | None = None, estado_dir=None) -> dict:
    """CONDICIÓN PREVIA, antes de la guardia: lanza la demanda de fondo."""
    return {"t": dem.ahora_iso(), "antes": dem.efecto_en_target(),
            "fondo": ram.lanzar_fondo("s29", _params(params))}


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
    registro["candado"] = candado()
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
                          "candado": candado(), "clients": ctl.metricas_clients(),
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
    return "s29: " + " · ".join(x for x in partes if x)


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
    return 0 if ram.probar(sys.modules[__name__], None, args.base, args.duracion, "s29") else 1


if __name__ == "__main__":
    sys.exit(main())
