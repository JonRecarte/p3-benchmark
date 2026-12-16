#!/usr/bin/env python3
"""
Avería 22 (fase A) · Disco · La versión nueva escribe logs o temporales sin control y llena su
volumen.

Pilar: Disco. Acción que la arregla (HIPÓTESIS del Excel): ROLLBACK_RELEASE. Fuente:
Komodor-SCALE26. Requisito del Excel: «Versiones sana y defectuosa registradas con hash».

QUÉ INYECTA (diseño aprobado por el autor el 08-12-2026; CLAUDE.md §7.1)
  1. CONDICIÓN PREVIA (`preparar()`, antes de la guardia): la DEMANDA DE FONDO (`_disco`).
  2. AVERÍA: una SUBIDA DE VERSIÓN del target, de la 0.3.0 (canónica) a la 0.3.1 (defectuosa a
     propósito; workloads/http-workload-target-0.3.1/README.md): trae una traza de peticiones
     activada por defecto que escribe ~8 KB por petición en `/data/tmp/trace-<pod>.jsonl`, sin
     rotar. Con el fondo (120/s) son ~1 MB/s: el volumen propio (256 MiB) se llena en minutos y
     entonces el target responde 500 a todo `POST /data`. Todas las versiones vacían `/data/tmp`
     al arrancar: volver a la 0.3.0 lo arregla (reiniciar la 0.3.1 lo alivia y vuelve a llenarse).
     La subida se hace en Karmada (`_despliegue.py`), como la haría un pipeline.

  DESDE EL 10-12-2026 (averías 40–42): canónica 0.5.0 (= 0.4.0 + validación de fuentes) y la
  versión de esta avería portada encima, la 0.5.1 (mismo código que la 0.4.1 y la 0.3.1).
  Lo medido que se cita abajo es sobre la 0.3.x y la 0.4.x.

PERSISTENCIA: hasta_retirada. `revert()` para la demanda y vuelve a la 0.5.0 (estado canónico).

PRESENTE = la 0.5.1 está EN VIGOR (Karmada, fog y todos los pods vivos la llevan, estén o no
listos) Y la demanda de fondo envía. El uso del volumen y el estado del registro se guardan como
registro (`/admin/journal`).

CLI (todos los subcomandos salvo `estado` tocan el testbed)
  python3 scenarios/s22_version_nueva_llena_volumen.py estado
  python3 scenarios/s22_version_nueva_llena_volumen.py probar --base 60 --duracion 300
  python3 scenarios/s22_version_nueva_llena_volumen.py revert
"""

import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _control as ctl  # noqa: E402
import _demanda as dem  # noqa: E402
import _despliegue as desp  # noqa: E402
import _disco as disco  # noqa: E402
import _ram as ram  # noqa: E402

AVERIA_ID = 22
NOMBRE = "La versión nueva escribe logs o temporales sin control y llena su volumen"
GRUPO = "Disco"
PILAR = ["Disco"]
ACCION_HIPOTESIS = "ROLLBACK_RELEASE"
PERSISTENCIA = "hasta_retirada"

CLUSTER = disco.CLUSTER
NAMESPACE = disco.NAMESPACE
WORKLOAD = disco.WORKLOAD
SONDA = dem.SONDA

T_MAX_SEGURIDAD_S = 900
TMP_RETIRADA_MI = 1.0          # retirada: /data/tmp vaciado por el pod nuevo
T_ESPERA_TMP_S = 60            # el pod viejo suelta la traza al terminar (segundos)

PARAMS_POR_DEFECTO = {
    "imagen": desp.IMAGEN_TRAZA,
    "fondo_rps": dem.PARAMS_FONDO["tasa_rps"],        # 100/s desde el 10-12-2026 (M1)
}

ESTADO_DIR_POR_DEFECTO = disco.estado_dir_por_defecto("s22")
FICHERO_REGISTRO = "inyecciones.jsonl"


def _d(estado_dir) -> Path:
    return dem.estado_dir(estado_dir, ESTADO_DIR_POR_DEFECTO)


def _params(params: dict | None) -> dict:
    return {**PARAMS_POR_DEFECTO, **(params or {})}


def tmp_vacio(j: list[dict]) -> bool:
    return bool(j) and all("error" not in x and (x.get("dirs_mi") or {}).get("tmp", 0)
                           < TMP_RETIRADA_MI for x in j)


# ============================================================
# Interfaz del motor
# ============================================================

def preparar(params: dict | None = None, estado_dir=None) -> dict:
    """CONDICIÓN PREVIA, antes de la guardia: lanza la demanda de fondo."""
    return disco.preparar_fondo("s22", _params(params))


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
        "antes": disco.efecto_disco(), "volumen_antes": disco.journal_target(),
        "fondo": ram.fondo_resumen(fondo), "t_inject": dem.ahora_iso(),
    }
    r = desp.desplegar(imagen=p["imagen"])
    registro["despliegue"] = {k: r.get(k) for k in ("parche", "destino", "ok", "tardo_s", "coincide")}
    registro["revision_fog"] = (r.get("estado") or {}).get("fog", {}).get("revision")
    registro["volumen"] = disco.journal_target()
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
                          "volumen": disco.journal_target(), "disco": disco.metricas_disco(),
                          "target_registro": dem.efecto_en_target()}}


def revert(estado_dir=None) -> str:
    """Para la demanda de fondo y vuelve a la 0.5.0 (estado canónico). Idempotente."""
    if estado_dir is not None:
        dem.FONDO.copiar_registro(_d(estado_dir))
    try:
        pids = dem.FONDO.parar()
    finally:
        r = desp.restaurar()
    partes = [f"demanda de fondo detenida (pids {pids})" if pids else "no había demanda de fondo",
              f"target devuelto a la versión canónica en {r.get('tardo_s')} s" if r.get("cambio")
              else ("target ya canónico" if r.get("ok") else "")]
    if not r.get("ok"):
        partes.append(f"TARGET NO RESTAURADO: {json.dumps(r.get('coincide'))}")
    return "s22: " + " · ".join(x for x in partes if x)


def verificar_retirada(estado_dir=None) -> dict:
    """Retirada = sin demanda de fondo, el target entero en la versión canónica (sin pods viejos
    borrándose) y `/data/tmp` vacío (lo vacía el pod nuevo al arrancar; el espacio de la traza se
    libera cuando termina el pod viejo)."""
    a = dem.FONDO.esperar_ausencia()
    e = desp.estado()
    c = desp.en_canonico(e)
    t0 = time.monotonic()
    j = disco.journal_target()
    while c["ok"] and not tmp_vacio(j) and time.monotonic() - t0 < T_ESPERA_TMP_S:
        time.sleep(5)
        j = disco.journal_target()
    return {"ok": a["ok"] and c["ok"] and c["pods_viejos_borrandose"] == 0 and tmp_vacio(j),
            "evidencia": {"fondo": a, "despliegue": c, "pods": e["pods"], "volumen": j,
                          "target": disco.efecto_disco()}}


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
    return 0 if disco.probar(sys.modules[__name__], None, args.base, args.duracion, "s22") else 1


if __name__ == "__main__":
    sys.exit(main())
