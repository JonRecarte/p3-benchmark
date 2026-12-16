#!/usr/bin/env python3
"""
Avería 11 (fase A) · CPU · Bucle de CPU en la versión nueva.

Pilar: CPU. Acción que la arregla (HIPÓTESIS del Excel): ROLLBACK_RELEASE. Fuente: Lou20.
Requisito del Excel: versiones sana y defectuosa registradas con hash.

QUÉ INYECTA (diseño aprobado por el autor el 07-12-2026: bucle de fondo)
  Una SUBIDA DE VERSIÓN del target, de la canónica a la defectuosa. Desde la decisión D1 de
  21–25: de la 0.3.0 a la 0.3.3 (workloads/http-workload-target-0.3.3 = 0.3.0 + el mismo defecto;
  hashes en CLAUDE.md §4). El 08-12-2026, de la 0.2.4 a la 0.2.6. Hasta entonces, de la 0.2.1 (sha256:bc05a2b9…) a la 0.2.2 (sha256:285e66f0…; la
  canónica cambió por la avería 17). La versión defectuosa trae una funcionalidad nueva,
  la deduplicación de eventos, con una tarea de fondo cuya pausa sale de un error de unidades
  (`timedelta.microseconds` en vez de `total_seconds()`): es 0 y la tarea gira sin parar,
  consumiendo toda la CPU que deja el límite, HAYA O NO TRÁFICO. Medido en local el 07-12-2026
  con 0,32 CPU: ~6000 purgas/s, CPU en el límite, `/health` 50–78 ms.
  La subida se hace en Karmada (`_despliegue.py`), como la haría un pipeline: fog hace un rolling
  update y el Deployment sube de revisión. Nada en la imagen ni en su log delata el defecto.
  SIN demanda de fondo (decisión 1: el bucle se ve sin tráfico).

  DESDE EL 10-12-2026 (averías 40–42): canónica 0.5.0 (= 0.4.0 + validación de fuentes) y la
  versión de esta avería portada encima, la 0.5.3 (mismo código que la 0.4.3 y la 0.3.3).
  Lo medido que se cita abajo es sobre la 0.3.x y la 0.4.x.

PERSISTENCIA: hasta_retirada. La versión defectuosa sigue desplegada pase lo que pase.
`revert()` vuelve al estado canónico (0.5.0).

PRESENTE = la versión defectuosa está EN VIGOR (Karmada, fog y todos los pods vivos la llevan, estén o no
listos). Las purgas por segundo (`/admin/store` de la versión defectuosa, inaccesible a las herramientas) se
guardan como registro del giro.

CLI (todos los subcomandos salvo `estado` tocan el testbed)
  python3 scenarios/s11_bucle_cpu_version_nueva.py estado
  python3 scenarios/s11_bucle_cpu_version_nueva.py probar --base 60 --duracion 300
  python3 scenarios/s11_bucle_cpu_version_nueva.py revert
"""

import argparse
import json
import sys
import time
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _control as ctl  # noqa: E402
import _demanda as dem  # noqa: E402
import _despliegue as desp  # noqa: E402

# ============================================================
# Identidad de la avería (hoja Averías del Excel, ID 11)
# ============================================================

AVERIA_ID = 11
NOMBRE = "Bucle de CPU en la versión nueva"
GRUPO = "CPU"
PILAR = ["CPU"]
ACCION_HIPOTESIS = "ROLLBACK_RELEASE"
PERSISTENCIA = "hasta_retirada"

CLUSTER = dem.CLUSTER
NAMESPACE = dem.NAMESPACE
WORKLOAD = dem.WORKLOAD
SONDA = dem.SONDA

T_MAX_SEGURIDAD_S = 900

PARAMS_POR_DEFECTO = {"imagen": desp.IMAGEN_DEFECTUOSA}

ESTADO_DIR_POR_DEFECTO = Path.home() / ".cache" / "p3" / "averias" / "s11"
FICHERO_REGISTRO = "inyecciones.jsonl"


def _d(estado_dir) -> Path:
    return dem.estado_dir(estado_dir, ESTADO_DIR_POR_DEFECTO)


def _params(params: dict | None) -> dict:
    return {**PARAMS_POR_DEFECTO, **(params or {})}


def giro() -> list[dict]:
    """Purgas hechas por cada pod de la versión defectuosa (`/admin/store`). Solo registro."""
    try:
        return [{"pod": s.get("pod"), "version": s.get("version"),
                 "purgas": (s.get("dedup") or {}).get("sweeps")} for s in ctl.target_store()]
    except Exception as e:
        return [{"error": repr(e)[:200]}]


# ============================================================
# Interfaz del motor
# ============================================================

def inject(run_id: str, params: dict | None = None, estado_dir=None) -> dict:
    d = _d(estado_dir)
    p = _params(params)
    if not desp.en_canonico(desp.estado())["ok"]:
        raise RuntimeError("el target no está en su estado canónico antes de inyectar")
    ctl.guardar_params(d, p)
    registro = {
        "run_id": run_id, "averia_id": AVERIA_ID, "nombre": NOMBRE,
        "cluster": CLUSTER, "namespace": NAMESPACE, "workload": WORKLOAD, "params": p,
        "antes": dem.efecto_cpu(), "t_inject": dem.ahora_iso(),
    }
    r = desp.desplegar(imagen=p["imagen"])
    registro["despliegue"] = {k: r.get(k) for k in ("parche", "destino", "ok", "tardo_s", "coincide")}
    registro["revision_fog"] = (r.get("estado") or {}).get("fog", {}).get("revision")
    registro["giro"] = giro()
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
    return {"ok": c["en_vigor"],
            "evidencia": {"despliegue": c, "pods": e["pods"], "giro": giro(),
                          "target_registro": dem.efecto_cpu()}}


def revert(estado_dir=None) -> str:
    """Vuelve al estado canónico (0.5.0). Idempotente."""
    r = desp.restaurar()
    if not r.get("ok"):
        return f"s11: TARGET NO RESTAURADO: {json.dumps(r.get('coincide'))}"
    if r.get("cambio"):
        return f"s11: target devuelto a la versión canónica en {r.get('tardo_s')} s"
    return "s11: target ya canónico"


def verificar_retirada(estado_dir=None) -> dict:
    """Retirada = el target desplegado entero en su estado canónico, sin pods viejos borrándose."""
    e = desp.estado()
    c = desp.en_canonico(e)
    return {"ok": c["ok"] and c["pods_viejos_borrandose"] == 0,
            "evidencia": {"despliegue": c, "pods": e["pods"], "target": dem.efecto_cpu()}}


# ============================================================
# Pruebas manuales (TOCAN EL TESTBED)
# ============================================================

def probar(base_s: int, duracion_s: int) -> bool:
    """`base_s` de base → inject → vigilar `duracion_s` (con el giro) → revert (siempre)."""
    d = _d(None)
    run_id = f"s11-prueba-{datetime.now():%Y%m%d-%H%M%S}"
    sano = True
    try:
        t0 = time.monotonic()
        while time.monotonic() - t0 < base_s:
            time.sleep(15)
            print(json.dumps({"t_s": int(time.monotonic() - t0), "fase": "base",
                              **dem.efecto_cpu()}), flush=True)
        reg = inject(run_id, None, d)
        print(f"inyectada en {reg['despliegue']['tardo_s']} s · revisión {reg['revision_fog']} "
              f"· giro {json.dumps(reg['giro'])}", flush=True)
        filas = dem.vigilar(verificar_activa, d, duracion_s)
        sano = all(f["activa"] for f in filas)
        if not sano:
            print("AVISO: la avería no estuvo presente en todas las lecturas", flush=True)
    finally:
        print(revert(d), flush=True)
        r = verificar_retirada(d)
        print(f"retirada verificada={r['ok']} · {json.dumps(r['evidencia']['despliegue'])}",
              flush=True)
        sano = sano and r["ok"]
    return sano


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    sub = ap.add_subparsers(dest="modo", required=True)
    sub.add_parser("estado", help="solo lectura")
    p = sub.add_parser("probar", help="inyectar, vigilar y retirar (TOCA EL TESTBED)")
    p.add_argument("--base", type=int, default=60)
    p.add_argument("--duracion", type=int, default=300)
    sub.add_parser("revert", help="retirar (TOCA EL TESTBED)")
    args = ap.parse_args(argv)

    if args.modo == "estado":
        print(json.dumps({"activa": verificar_activa(), "retirada": verificar_retirada()},
                         ensure_ascii=False, indent=2))
        return 0
    if args.modo == "revert":
        print(revert())
        res = verificar_retirada()
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0 if res["ok"] else 1
    return 0 if probar(args.base, args.duracion) else 1


if __name__ == "__main__":
    sys.exit(main())
