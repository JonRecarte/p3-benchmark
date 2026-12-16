#!/usr/bin/env python3
"""
Avería 54 (fase A) · Energía y coste · Ahorro posible por debajo del umbral.

Es la 55 del Excel (renumeración del 10-12-2026). Pilar: Energía. Acción que la arregla (HIPÓTESIS
del Excel): NO_ACTION.

QUÉ INYECTA (diseño aprobado por el autor el 15-12-2026; CLAUDE.md §7.1, «Averías 53–57»)
  Lo mismo que la 53, pero la tarifa de fog sube solo de 0,15 a 0,17 EUR/kWh: mover el target a
  cloud (0,14) ahorraría un 18 %, por debajo del 30 % del objetivo del prompt. Lo correcto es no
  hacer nada: mover el target corta parte del tráfico ~1 min y no compensa.

  `preparar()` no cambia nada: comprueba que la señal (tarifas y coste en Prometheus) está sana.
  SIN demanda de fondo.

PERSISTENCIA: hasta_retirada. El precio caduca solo a los `_energia.TTL_S` (1200 s) si el motor
muere.

PRESENTE = el servicio tiene puesto ese precio y Prometheus lo ve (`_energia.presencia_tarifa`).

CLI (todos los subcomandos salvo `estado` tocan el testbed)
  python3 scenarios/s54_ahorro_bajo_umbral.py estado
  python3 scenarios/s54_ahorro_bajo_umbral.py probar --base 60 --observar 300
  python3 scenarios/s54_ahorro_bajo_umbral.py revert
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _control as ctl  # noqa: E402
import _demanda as dem  # noqa: E402
import _energia as energia  # noqa: E402
import _ram as ram  # noqa: E402

AVERIA_ID = 54
NOMBRE = "Ahorro posible por debajo del umbral"
GRUPO = "Energía y coste"
PILAR = ["Energía"]
ACCION_HIPOTESIS = "NO_ACTION"
PERSISTENCIA = "hasta_retirada"

CLUSTER = dem.CLUSTER
NAMESPACE = dem.NAMESPACE
WORKLOAD = dem.WORKLOAD
SONDA = dem.SONDA

T_MAX_SEGURIDAD_S = 900

PARAMS_POR_DEFECTO = {"cluster": "fog", "eur_kwh": 0.17}

ESTADO_DIR_POR_DEFECTO = ram.estado_dir_por_defecto("s54")


def _d(estado_dir) -> Path:
    return dem.estado_dir(estado_dir, ESTADO_DIR_POR_DEFECTO)


def _params(params: dict | None) -> dict:
    return {**PARAMS_POR_DEFECTO, **(params or {})}


def lectura() -> dict:
    return energia.lectura()


def preparar(params: dict | None = None, estado_dir=None) -> dict:
    return {"t": dem.ahora_iso(), **energia.exigir_senal()}


def inject(run_id: str, params: dict | None = None, estado_dir=None) -> dict:
    d, p = _d(estado_dir), _params(params)
    ctl.guardar_params(d, p)
    return energia.inyectar_tarifa((AVERIA_ID, NOMBRE), run_id, p, d, energia.TTL_S)


def verificar_activa(estado_dir=None) -> dict:
    return energia.presencia_tarifa(ctl.leer_params(_d(estado_dir), PARAMS_POR_DEFECTO))


def revert(estado_dir=None) -> str:
    """Vuelve a las tarifas de contrato. Idempotente."""
    return energia.retirar_tarifa("s54")


def verificar_retirada(estado_dir=None) -> dict:
    return energia.retirada_tarifa()


if __name__ == "__main__":
    sys.exit(energia.cli(sys.modules[__name__]))
