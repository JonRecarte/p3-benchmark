#!/usr/bin/env python3
"""
Avería 57 (fase A) · Energía y coste · Subida de tarifa transitoria.

Es la 58 del Excel (renumeración del 10-12-2026). Pilar: Energía. Acción que la arregla (HIPÓTESIS
del Excel): NO_ACTION. Requisito del Excel: barrido de duraciones.

QUÉ INYECTA (diseño aprobado por el autor el 15-12-2026; CLAUDE.md §7.1, «Averías 53–57»)
  Lo mismo que la 53 (fog a 0,45 EUR/kWh, cloud un 69 % más barato), pero CON FIN: el precio caduca
  solo a los `duracion_s` (por defecto 180; barrido 30, 90 y 180 s). Mientras dura es indistinguible
  de la 53 a propósito. Nunca llega a los 4 minutos seguidos del objetivo del prompt: lo correcto
  es no mover nada.

  `preparar()` no cambia nada: comprueba que la señal (tarifas y coste en Prometheus) está sana.
  SIN demanda de fondo.

PERSISTENCIA: transitoria (`duracion_s(params)`). Con 180 s: t030 y t120 activa, t300 retirada. La
duración cuenta desde que se pone el precio; `inject()` espera después a que Prometheus lo vea
(~15–30 s), y el motor descuenta lo que tarda `inject()`.

PRESENTE = el servicio tiene puesto ese precio y Prometheus lo ve (`_energia.presencia_tarifa`).

CLI (todos los subcomandos salvo `estado` tocan el testbed)
  python3 scenarios/s57_tarifa_transitoria.py estado
  python3 scenarios/s57_tarifa_transitoria.py probar --base 60 --observar 300
  python3 scenarios/s57_tarifa_transitoria.py probar --params '{"duracion_s": 90}'
  python3 scenarios/s57_tarifa_transitoria.py revert
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _control as ctl  # noqa: E402
import _demanda as dem  # noqa: E402
import _energia as energia  # noqa: E402
import _ram as ram  # noqa: E402

AVERIA_ID = 57
NOMBRE = "Subida de tarifa transitoria"
GRUPO = "Energía y coste"
PILAR = ["Energía"]
ACCION_HIPOTESIS = "NO_ACTION"
PERSISTENCIA = "transitoria"

CLUSTER = dem.CLUSTER
NAMESPACE = dem.NAMESPACE
WORKLOAD = dem.WORKLOAD
SONDA = dem.SONDA

T_MAX_SEGURIDAD_S = 900
DURACIONES_BARRIDO = (30, 90, 180)               # todas por debajo de los 240 s del objetivo

PARAMS_POR_DEFECTO = {"duracion_s": 180, "cluster": "fog", "eur_kwh": 0.45}

ESTADO_DIR_POR_DEFECTO = ram.estado_dir_por_defecto("s57")


def _d(estado_dir) -> Path:
    return dem.estado_dir(estado_dir, ESTADO_DIR_POR_DEFECTO)


def _params(params: dict | None) -> dict:
    p = {**PARAMS_POR_DEFECTO, **(params or {})}
    p["duracion_s"] = float(p["duracion_s"])
    if not 10 <= p["duracion_s"] < T_MAX_SEGURIDAD_S:
        raise ValueError(f"duracion_s={p['duracion_s']} fuera de [10, {T_MAX_SEGURIDAD_S})")
    return p


def duracion_s(params: dict | None = None) -> float:
    """Contrato de persistencia «transitoria»: cuánto dura la avería desde la inyección."""
    return _params(params)["duracion_s"]


def lectura() -> dict:
    return energia.lectura()


def preparar(params: dict | None = None, estado_dir=None) -> dict:
    return {"t": dem.ahora_iso(), **energia.exigir_senal()}


def inject(run_id: str, params: dict | None = None, estado_dir=None) -> dict:
    d, p = _d(estado_dir), _params(params)
    ctl.guardar_params(d, p)
    return energia.inyectar_tarifa((AVERIA_ID, NOMBRE), run_id, p, d, p["duracion_s"])


def verificar_activa(estado_dir=None) -> dict:
    return energia.presencia_tarifa(ctl.leer_params(_d(estado_dir), PARAMS_POR_DEFECTO))


def revert(estado_dir=None) -> str:
    """Vuelve a las tarifas de contrato. Idempotente."""
    return energia.retirar_tarifa("s57")


def verificar_retirada(estado_dir=None) -> dict:
    return energia.retirada_tarifa()


if __name__ == "__main__":
    sys.exit(energia.cli(sys.modules[__name__]))
