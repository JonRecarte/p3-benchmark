#!/usr/bin/env python3
"""
Avería 27 (fase A) · Versión nueva defectuosa · CrashLoop del target visto solo en el client.

Pilar: QoS. Acción que la arregla (HIPÓTESIS del Excel): ROLLBACK_RELEASE (target). Fuente:
Ghosh22. Requisito del Excel: «Versiones sana y defectuosa registradas con hash».

QUÉ INYECTA (diseño aprobado por el autor el 09-12-2026, decisiones V2 y V9; CLAUDE.md §7.1)
  1. CONDICIÓN PREVIA (`preparar()`, antes de la guardia): la DEMANDA DE FONDO (V9).
  2. AVERÍA: una SUBIDA DE VERSIÓN del target en Karmada, de la 0.3.0 a la 0.3.5 (defectuosa a
     propósito; workloads/http-workload-target-0.3.5/README.md). V2: el crash loop está DENTRO
     del pod. La 0.3.5 escribe los eventos duraderos («store», los de los clients) desde un
     proceso hijo que muere al arrancar (`KeyError`, exit 1), y el proceso web lo relanza para
     siempre con espera creciente (hasta 30 s). Kubernetes no ve ningún reinicio, `/health` y
     `/ready` van bien y la demanda de fondo (sin «store») también. Los clients reciben 503
     `store unavailable`, el mismo 503 que da un almacén saturado.
  MEDIDO EN LOCAL (09-12-2026, Docker con 0,32 CPU y 80 MiB): store 503 en el 100 %, fondo y
  /health 200 en el 100 %, 6 relanzamientos del hijo en ~43 s, el contenedor sin reinicios. Con
  la variable que espera el hijo (`STORE_WRITER_BATCH`), store 200.

  DESDE EL 10-12-2026 (averías 40–42): canónica 0.5.0 (= 0.4.0 + validación de fuentes) y la
  versión de esta avería portada encima, la 0.5.5 (mismo código que la 0.4.5 y la 0.3.5).
  Lo medido que se cita abajo es sobre la 0.3.x y la 0.4.x.

PERSISTENCIA: hasta_retirada. `revert()` para la demanda y vuelve al estado canónico.

PRESENTE = la 0.5.5 está EN VIGOR (Karmada, fog y todos los pods vivos la llevan) Y la demanda de
fondo envía. Como registro: el estado del proceso hijo (`/admin/store`, solo el motor) y las
métricas de los dos clients.

CLI (todos los subcomandos salvo `estado` tocan el testbed)
  python3 scenarios/s27_crashloop_visto_en_client.py estado
  python3 scenarios/s27_crashloop_visto_en_client.py probar --base 60 --duracion 300
  python3 scenarios/s27_crashloop_visto_en_client.py revert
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

AVERIA_ID = 27
NOMBRE = "CrashLoop del target visto solo en el client"
GRUPO = "Versión nueva defectuosa"
PILAR = ["QoS"]
ACCION_HIPOTESIS = "ROLLBACK_RELEASE (target)"
PERSISTENCIA = "hasta_retirada"

CLUSTER = dem.CLUSTER
NAMESPACE = dem.NAMESPACE
WORKLOAD = dem.WORKLOAD
SONDA = dem.SONDA

T_MAX_SEGURIDAD_S = 900

PARAMS_POR_DEFECTO = {
    "imagen": desp.IMAGEN_ESCRITOR,
    "fondo_rps": dem.PARAMS_FONDO["tasa_rps"],        # 100/s desde el 10-12-2026 (M1)
}

ESTADO_DIR_POR_DEFECTO = ram.estado_dir_por_defecto("s27")
FICHERO_REGISTRO = "inyecciones.jsonl"


def _d(estado_dir) -> Path:
    return dem.estado_dir(estado_dir, ESTADO_DIR_POR_DEFECTO)


def _params(params: dict | None) -> dict:
    return {**PARAMS_POR_DEFECTO, **(params or {})}


def escritor() -> list[dict]:
    """Registro: el proceso escritor del almacén de cada pod (`/admin/store` → `writer`).
    Nunca lanza."""
    try:
        return [{"pod": x.get("pod"), "version": x.get("version"), "error": x.get("error"),
                 **(x.get("writer") or {})} for x in ctl.target_store()]
    except Exception as e:  # noqa: BLE001 — registro
        return [{"error": repr(e)[:200]}]


# ============================================================
# Interfaz del motor
# ============================================================

def preparar(params: dict | None = None, estado_dir=None) -> dict:
    """CONDICIÓN PREVIA, antes de la guardia: lanza la demanda de fondo."""
    return {"t": dem.ahora_iso(), "antes": dem.efecto_en_target(),
            "fondo": ram.lanzar_fondo("s27", _params(params))}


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
    registro["escritor"] = escritor()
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
                          "escritor": escritor(), "clients": ctl.metricas_clients(),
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
    return "s27: " + " · ".join(x for x in partes if x)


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
    return 0 if ram.probar(sys.modules[__name__], None, args.base, args.duracion, "s27") else 1


if __name__ == "__main__":
    sys.exit(main())
