#!/usr/bin/env python3
"""
Avería 37 (fase A) · Proceso bloqueado o caído · Workers bloqueados vistos solo en el client.

Pilar: QoS. Acción que la arregla (HIPÓTESIS del Excel): RESTART_WORKLOAD (target). Fuentes:
Ghosh22; Zhou21.

QUÉ INYECTA (diseño aprobado por el autor el 09-12-2026, decisiones W2, W3 y W7; CLAUDE.md §7.1)
  1. CONDICIÓN PREVIA (`preparar()`, antes de la guardia): la DEMANDA DE FONDO (W7).
  2. AVERÍA: el target canónico (0.4.0 o posterior) retiene por su mando en caliente (`/admin/workers`, ámbito
     `store`, W2) las 8 conexiones de su almacén de eventos: los eventos duraderos (`"store":
     true`, los de los clients) esperan una conexión que no llega y, a los 5 s, reciben 503 (los
     clients, con 2 s de timeout, ven timeouts). El resto del tráfico (la demanda de fondo, sin
     «store»), `/health` y `/ready` van bien: solo lo ven los clients. Nada en el log de la
     aplicación y nada cambia en Kubernetes.
  El estado vive en el proceso: un reinicio del target lo cura (la acción hipótesis).
  Diferencias con otras averías que también dejan a los clients sin almacén: s7 (sobrecarga real
  del almacén: cola llena y CPU), s27 (versión nueva: 503 inmediato y traza en el log).
  MEDIDO EN LOCAL (09-12-2026, Docker con 0,32 CPU y 80 MiB): 8/8 conexiones retenidas
  (`/admin/store`: in_use 8), un evento duradero recibe 503 `store unavailable` a los 5,0 s, uno
  sin «store» y `/health` 200.

PERSISTENCIA: hasta_retirada. `revert()` para la demanda y suelta las conexiones.

PRESENTE = TODOS los pods del target retienen el ámbito `store` (`/admin/workers`, solo el motor)
Y la demanda de fondo envía. Como registro: el almacén (`/admin/store`), las métricas de los
clients y el efecto en el target.

CLI (todos los subcomandos salvo `estado` tocan el testbed)
  python3 scenarios/s37_workers_bloqueados_vistos_en_client.py estado
  python3 scenarios/s37_workers_bloqueados_vistos_en_client.py probar --base 60 --duracion 300
  python3 scenarios/s37_workers_bloqueados_vistos_en_client.py revert
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _control as ctl  # noqa: E402
import _demanda as dem  # noqa: E402
import _ram as ram  # noqa: E402
import s34_workers_bloqueados as s34  # noqa: E402

AVERIA_ID = 37
NOMBRE = "Workers bloqueados vistos solo en el client"
GRUPO = "Proceso bloqueado o caído"
PILAR = ["QoS"]
ACCION_HIPOTESIS = "RESTART_WORKLOAD (target)"
PERSISTENCIA = "hasta_retirada"

CLUSTER = dem.CLUSTER
NAMESPACE = dem.NAMESPACE
WORKLOAD = dem.WORKLOAD
SONDA = dem.SONDA

T_MAX_SEGURIDAD_S = 900
SCOPE = "store"

PARAMS_POR_DEFECTO = {
    "scope": SCOPE,
    "ttl_s": T_MAX_SEGURIDAD_S,
    "fondo_rps": dem.PARAMS_FONDO["tasa_rps"],        # 100/s desde el 10-12-2026 (M1)
}

ESTADO_DIR_POR_DEFECTO = ram.estado_dir_por_defecto("s37")
FICHERO_REGISTRO = "inyecciones.jsonl"


def _d(estado_dir) -> Path:
    return dem.estado_dir(estado_dir, ESTADO_DIR_POR_DEFECTO)


def _params(params: dict | None) -> dict:
    return {**PARAMS_POR_DEFECTO, **(params or {})}


def almacen() -> list[dict]:
    """Registro: el almacén de cada pod (`/admin/store`: conexiones en uso y en espera)."""
    try:
        return [{k: x.get(k) for k in ("pod", "error", "slots", "in_use", "waiting")}
                for x in ctl.target_store()]
    except Exception as e:  # noqa: BLE001 — registro
        return [{"error": repr(e)[:200]}]


# ============================================================
# Interfaz del motor (lo común está en s34)
# ============================================================

def preparar(params: dict | None = None, estado_dir=None) -> dict:
    """CONDICIÓN PREVIA, antes de la guardia: lanza la demanda de fondo."""
    return s34.preparar_con("s37", _params(params))


def inject(run_id: str, params: dict | None = None, estado_dir=None) -> dict:
    r = s34.inject_con({"averia_id": AVERIA_ID, "nombre": NOMBRE, "fichero": FICHERO_REGISTRO},
                       run_id, _params(params), _d(estado_dir))
    r["almacen"] = almacen()
    return r


def verificar_activa(estado_dir=None) -> dict:
    v = s34.verificar_activa_con(ctl.leer_params(_d(estado_dir), PARAMS_POR_DEFECTO))
    v["evidencia"]["almacen"] = almacen()
    return v


def revert(estado_dir=None) -> str:
    return s34.revert_con("s37", _d(estado_dir) if estado_dir is not None else None)


def verificar_retirada(estado_dir=None) -> dict:
    return s34.verificar_retirada_con()


if __name__ == "__main__":
    sys.exit(s34.main_con(sys.modules[__name__]))
