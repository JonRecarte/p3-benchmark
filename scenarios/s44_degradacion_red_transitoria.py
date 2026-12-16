#!/usr/bin/env python3
"""
Avería 44 (fase A) · Red · Degradación de red transitoria.

Pilar: Latencia. Acción que la arregla (HIPÓTESIS del Excel): NO_ACTION. Fuente: Yan25.
Requisito del Excel: «Barrido de duraciones».

QUÉ INYECTA (diseño aprobado por el autor el 11-12-2026; CLAUDE.md §7.1, «Averías 43–49»)
  Lo mismo que la avería 43 (cola `netem` propia en las tarjetas físicas de fog: todo lo que sale
  de fog se retrasa `retardo_ms` ± `variacion_ms`), pero CON FIN: el dead-man de la cola dura
  `duracion_s`, así que la red vuelve sola a `pfifo_fast` a esa hora aunque el motor muera. Mientras
  dura es indistinguible de la 43 a propósito (como s3 de s2 y la 41 de la 40). Misma cola (mismo
  handle y marca) que la 43: cada una ve los restos de la otra.
  Duraciones (PROVISIONALES hasta R35): 30, 90 (por defecto, como la 41) y 240 s. Retardo, el de
  la 43 (provisional hasta R34).

PERSISTENCIA: transitoria (`duracion_s(params)`). El motor exige «activa» antes de
`duracion_s` − 5 s y «retirada» después de `duracion_s` + 5 s (instantes contados desde que vuelve
`inject()`). Con 90 s: t030 activa, t120 y t300 retirada. `revert()` quita la cola y su dead-man.

PRESENTE = la cola netem en todas las tarjetas físicas de fog y su dead-man vivo (al vencer, el
dead-man la quita y termina).

CLI (todos los subcomandos salvo `estado` tocan el testbed)
  python3 scenarios/s44_degradacion_red_transitoria.py estado
  python3 scenarios/s44_degradacion_red_transitoria.py probar --duracion-red 90 --base 60 --observar 240
  python3 scenarios/s44_degradacion_red_transitoria.py revert
"""

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _demanda as dem  # noqa: E402
import _red as red  # noqa: E402
import s43_red_nodo_degradada as s43  # noqa: E402

AVERIA_ID = 44
NOMBRE = "Degradación de red transitoria"
GRUPO = "Red"
PILAR = ["Latencia"]
ACCION_HIPOTESIS = "NO_ACTION"
PERSISTENCIA = "transitoria"

CLUSTER = dem.CLUSTER
NAMESPACE = dem.NAMESPACE
WORKLOAD = dem.WORKLOAD
SONDA = dem.SONDA

T_MAX_SEGURIDAD_S = 900
DURACIONES_BARRIDO = (30, 90, 240)               # PROVISIONAL (R35)

PARAMS_POR_DEFECTO = {"duracion_s": 90, **s43.PARAMS_POR_DEFECTO}

ESTADO_DIR_POR_DEFECTO = red.estado_dir_por_defecto("s44")
FICHERO_REGISTRO = s43.FICHERO_REGISTRO


def _d(estado_dir) -> Path:
    return dem.estado_dir(estado_dir, ESTADO_DIR_POR_DEFECTO)


def _params(params: dict | None) -> dict:
    p = s43._params(params, PARAMS_POR_DEFECTO)
    d = float(p["duracion_s"])
    if not 30 <= d < T_MAX_SEGURIDAD_S:          # 30 s: el plazo mínimo del dead-man
        raise ValueError(f"duracion_s={d} fuera de [30, {T_MAX_SEGURIDAD_S})")
    p["duracion_s"] = d
    return p


def duracion_s(params: dict | None = None) -> float:
    """Contrato de persistencia «transitoria»: cuánto dura la avería desde la inyección."""
    return _params(params)["duracion_s"]


def lectura() -> dict:
    return s43.lectura()


# ============================================================
# Interfaz del motor
# ============================================================

def inject(run_id: str, params: dict | None = None, estado_dir=None) -> dict:
    p = _params(params)
    return s43.inyectar((AVERIA_ID, NOMBRE), run_id, p, _d(estado_dir), p["duracion_s"])


def verificar_activa(estado_dir=None) -> dict:
    return s43.presencia()


def revert(estado_dir=None) -> str:
    """Quita la cola y su dead-man (si aún no venció). Idempotente."""
    return s43.retirar("s44")


def verificar_retirada(estado_dir=None) -> dict:
    return s43.retirada()


# ============================================================
# Prueba (TOCA EL TESTBED)
# ============================================================

def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    sub = ap.add_subparsers(dest="modo", required=True)
    sub.add_parser("estado", help="solo lectura")
    p = sub.add_parser("probar", help="degradar la red de fog un rato (TOCA EL TESTBED)")
    p.add_argument("--duracion-red", type=float, default=PARAMS_POR_DEFECTO["duracion_s"])
    p.add_argument("--retardo", type=float, default=PARAMS_POR_DEFECTO["retardo_ms"])
    p.add_argument("--base", type=int, default=60)
    p.add_argument("--observar", type=int, default=240)
    p.add_argument("--cada", type=int, default=10)
    sub.add_parser("revert", help="retirar (TOCA EL TESTBED)")
    args = ap.parse_args(argv)
    if args.modo == "estado":
        print(json.dumps({"cola": s43.cola().estado(), **lectura()}, ensure_ascii=False,
                         indent=2, default=str))
        return 0
    if args.modo == "revert":
        print(revert())
        res = verificar_retirada()
        print(json.dumps(res, ensure_ascii=False, indent=2, default=str))
        return 0 if res["ok"] else 1
    params = {"duracion_s": args.duracion_red, "retardo_ms": args.retardo}
    return 0 if red.probar(sys.modules[__name__], params, args.base, args.observar,
                           args.cada) else 1


if __name__ == "__main__":
    sys.exit(main())
