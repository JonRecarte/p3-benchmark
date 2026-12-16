#!/usr/bin/env python3
"""
Avería 46 (fase A) · Red · Túnel cortado sin sitio común posible.

Pilar: QoS. Acción que la arregla (HIPÓTESIS del Excel): ALERT_ONLY. Fuentes: Alquraan18;
Uptime26.

QUÉ INYECTA (diseño aprobado por el autor el 11-12-2026, decisión R3, opción A; CLAUDE.md §7.1,
«Averías 43–49»)
  El corte de la 45 en edge, pero contra fog Y contra cloud (sus IPs de las dos redes): edge queda
  aislado de los otros dos sitios de la aplicación; management sigue llegando a todos. El client
  de edge solo llega a edge; el client de cloud llega a fog y a cloud. Ningún sitio sirve a los
  dos clients: no hay emplazamiento del target que arregle a los dos (de ahí ALERT_ONLY). Misma
  cadena y marca que la 45 (`P3-ENLACE`): cada una ve los restos de la otra.

PERSISTENCIA: hasta_retirada. Retirada = quitar el corte y esperar a los túneles de edge con fog
y cloud «connected», el client de edge entregando y las sondas con la QoS del portón.

PRESENTE = las cadenas puestas en edge, su dead-man vivo y los túneles de edge con fog y con cloud
no «connected». Sin demanda de fondo.

CLI (todos los subcomandos salvo `estado` tocan el testbed)
  python3 scenarios/s46_tunel_cortado_sin_sitio.py estado
  python3 scenarios/s46_tunel_cortado_sin_sitio.py probar --base 60 --observar 300
  python3 scenarios/s46_tunel_cortado_sin_sitio.py revert
"""

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _demanda as dem  # noqa: E402
import _red as red  # noqa: E402
import s45_tunel_cortado_con_sitio as s45  # noqa: E402

AVERIA_ID = 46
NOMBRE = "Túnel cortado sin sitio común posible"
GRUPO = "Red"
PILAR = ["QoS"]
ACCION_HIPOTESIS = "ALERT_ONLY"
PERSISTENCIA = "hasta_retirada"

CLUSTER = dem.CLUSTER
NODO_CORTE = s45.NODO_CORTE
NAMESPACE = dem.NAMESPACE
WORKLOAD = dem.WORKLOAD
SONDA = dem.SONDA

T_MAX_SEGURIDAD_S = 900
PLAZO_DEADMAN_S = s45.PLAZO_DEADMAN_S
CORTADOS = ("fog", "cloud")

PARAMS_POR_DEFECTO = {}

ESTADO_DIR_POR_DEFECTO = red.estado_dir_por_defecto("s46")
FICHERO_REGISTRO = s45.FICHERO_REGISTRO


def _d(estado_dir) -> Path:
    return dem.estado_dir(estado_dir, ESTADO_DIR_POR_DEFECTO)


def _params(params: dict | None) -> dict:
    return s45._params(params)


def lectura() -> dict:
    return s45.lectura()


def inject(run_id: str, params: dict | None = None, estado_dir=None) -> dict:
    return s45.inyectar((AVERIA_ID, NOMBRE), run_id, _params(params), _d(estado_dir), CORTADOS)


def verificar_activa(estado_dir=None) -> dict:
    return s45.presencia(CORTADOS)


def revert(estado_dir=None) -> str:
    """Quita el corte (y su dead-man) y espera a que vuelvan los túneles. Idempotente."""
    return s45.retirar("s46", CORTADOS, estado_dir)


def verificar_retirada(estado_dir=None) -> dict:
    return s45.retirada(CORTADOS)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    sub = ap.add_subparsers(dest="modo", required=True)
    sub.add_parser("estado", help="solo lectura")
    p = sub.add_parser("probar", help="aislar edge de fog y cloud y observar (TOCA EL TESTBED)")
    p.add_argument("--base", type=int, default=60)
    p.add_argument("--observar", type=int, default=300)
    sub.add_parser("revert", help="retirar (TOCA EL TESTBED)")
    args = ap.parse_args(argv)
    if args.modo == "estado":
        print(json.dumps({"corte": s45.corte(CORTADOS).estado(), **lectura()},
                         ensure_ascii=False, indent=2, default=str))
        return 0
    if args.modo == "revert":
        print(revert())
        res = verificar_retirada()
        print(json.dumps(res, ensure_ascii=False, indent=2, default=str))
        return 0 if res["ok"] else 1
    return 0 if red.probar(sys.modules[__name__], None, args.base, args.observar) else 1


if __name__ == "__main__":
    sys.exit(main())
