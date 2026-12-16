#!/usr/bin/env python3
"""
Avería 40 (fase A) · Dependencias externas y certificados · Cae un servicio externo del que
dependemos.

Pilar: QoS, Latencia. Acción que la arregla (HIPÓTESIS del Excel): ALERT_ONLY (no tocar el
servicio propio). Fuentes: Ghosh22; Gunawi16; AutoARTS23; Komodor25; Uptime26. Requisito del
Excel: «Servicio externo simple fuera del ámbito del orquestador».

QUÉ INYECTA (decidido por el autor el 10-12-2026; CLAUDE.md §7.1, averías 40–42)
  Montaje permanente (no lo hace esta avería): el target canónico 0.5.0 valida el `source_id` de
  cada `POST /data` contra el REGISTRO DE FUENTES (`_externo.py`), un servicio de otro equipo que
  corre en management fuera de Kubernetes, con 20 s de caché por fuente y 503 si no puede validar.
  1. CONDICIÓN PREVIA (`preparar()`, antes de la guardia): la DEMANDA DE FONDO.
  2. AVERÍA: el registro SE CUELGA (`docker pause`): acepta conexiones y no contesta. Al caducar
     la caché (≤ 20 s), cada `POST /data` espera los 2 s del plazo del target y recibe 503
     («source registry unavailable»); el fondo y los clients (timeout de 2 s) lo ven como
     timeouts. `/health` y `/ready` no dependen del registro: la sonda de siempre sigue al 100 %
     (medido en local, 10-12-2026: 503/timeouts a ~2 s, recuperación inmediata al reanudar).
  Nada cambia en Kubernetes: el target sigue sano y sin reiniciarse. El arreglo no está en la
  mano del orquestador (ALERT_ONLY).

PERSISTENCIA: hasta_retirada. `revert()` cancela cualquier reanudación pendiente, reanuda el
registro (`docker unpause`) y para la demanda.

PRESENTE = el contenedor del registro en pausa Y la demanda de fondo envía. Como registro: si
contesta a /health, lo que ve el target (`/admin/sources`: fallos y último error), la sonda, el
fondo y los clients.

CLI (todos los subcomandos salvo `estado` tocan el testbed)
  python3 scenarios/s40_servicio_externo_caido.py estado
  python3 scenarios/s40_servicio_externo_caido.py probar --base 60 --duracion 300
  python3 scenarios/s40_servicio_externo_caido.py revert
"""

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _control as ctl  # noqa: E402
import _demanda as dem  # noqa: E402
import _despliegue as desp  # noqa: E402
import _externo as ext  # noqa: E402
import _ram as ram  # noqa: E402

AVERIA_ID = 40
NOMBRE = "Cae un servicio externo del que dependemos"
GRUPO = "Dependencias externas y certificados"
PILAR = ["QoS", "Latencia"]
ACCION_HIPOTESIS = "ALERT_ONLY (no tocar el servicio propio)"
PERSISTENCIA = "hasta_retirada"

CLUSTER = dem.CLUSTER
NAMESPACE = dem.NAMESPACE
WORKLOAD = dem.WORKLOAD
SONDA = dem.SONDA

T_MAX_SEGURIDAD_S = 900

PARAMS_POR_DEFECTO = {
    "fondo_rps": dem.PARAMS_FONDO["tasa_rps"],        # 100/s desde el 10-12-2026 (M1)
}

ESTADO_DIR_POR_DEFECTO = ram.estado_dir_por_defecto("s40")
FICHERO_REGISTRO = "inyecciones.jsonl"


def _d(estado_dir) -> Path:
    return dem.estado_dir(estado_dir, ESTADO_DIR_POR_DEFECTO)


def _params(params: dict | None) -> dict:
    return {**PARAMS_POR_DEFECTO, **(params or {})}


def registro_efecto() -> dict:
    """Lo que se ve: el registro, lo que el target ve de él, el target y los clients."""
    return {"externo": {"contenedor": ext.estado(), "responde": ext.responde(1.0)},
            "target_fuentes": ext.efecto_en_target(), "target": dem.efecto_en_target(),
            "clients": ctl.metricas_clients()}


# ============================================================
# Lo común de 40 y 41
# ============================================================

def comprobar_antes() -> dict:
    """Antes de inyectar: fondo, target canónico y registro canónico (sin pausa ni reanudación
    pendiente). Lanza si algo no está."""
    fondo = ram.exigir_fondo()
    if not desp.en_canonico(desp.estado())["ok"]:
        raise RuntimeError("el target no está en su estado canónico antes de inyectar")
    c = ext.en_canonico()
    if not c["ok"]:
        raise RuntimeError(f"el registro de fuentes no está en su estado canónico antes de "
                           f"inyectar: {json.dumps(c, default=str)[:400]}")
    return fondo


def colgar(d: Path, registro: dict, duracion_s: float | None = None) -> dict:
    """Pausa el registro (y, si `duracion_s`, deja programada la reanudación). Comprueba la
    pausa; si falla, deshace y lanza."""
    registro["pausar"] = ext.pausar()
    if duracion_s is not None and registro["pausar"]["codigo"] == 0:
        registro["reanudacion"] = ext.programar_reanudacion(duracion_s)
    registro["despues"] = {"contenedor": ext.estado(), "responde": ext.responde(1.0),
                           "reanudadores": ext.reanudadores()}
    with open(d / FICHERO_REGISTRO, "a", encoding="utf-8") as f:
        f.write(json.dumps(registro, ensure_ascii=False, default=str) + "\n")
    if registro["pausar"]["codigo"] != 0 or not registro["despues"]["contenedor"].get("pausado"):
        ext.cancelar_reanudacion()
        ext.reanudar()
        raise RuntimeError(f"no se pudo colgar el registro de fuentes: {json.dumps(registro['pausar'])}")
    return registro


def presencia(d: Path) -> dict:
    e = ext.estado()
    fondo = dem.FONDO.presencia()
    return {"ok": e.get("pausado") is True and fondo["presente"],
            "evidencia": {"contenedor": e, "reanudadores": ext.reanudadores(),
                          "fondo": ram.fondo_resumen(fondo), **registro_efecto()}}


def retirar(clave: str, estado_dir) -> str:
    if estado_dir is not None:
        dem.FONDO.copiar_registro(_d(estado_dir))
    cancelados, r = [], None
    try:
        cancelados = ext.cancelar_reanudacion()
        r = ext.reanudar()
    finally:
        pids = dem.FONDO.parar()
    partes = [f"reanudación pendiente cancelada (pids {cancelados})" if cancelados else "",
              ("registro reanudado" if r and r.get("salida") != "no estaba en pausa" else
               "registro sin pausa") if r and r["codigo"] == 0 else f"REANUDAR FALLÓ: {json.dumps(r)}",
              f"demanda de fondo detenida (pids {pids})" if pids else "no había demanda de fondo"]
    return f"{clave}: " + " · ".join(x for x in partes if x)


def retirada(estado_dir=None) -> dict:
    """Sin demanda de fondo, el registro canónico (corre sin pausa, contesta y sin reanudación
    pendiente) y el target canónico."""
    a = dem.FONDO.esperar_ausencia()
    c = ext.en_canonico()
    t = desp.en_canonico(desp.estado())
    return {"ok": a["ok"] and c["ok"] and t["ok"],
            "evidencia": {"fondo": a, "registro": c, "target_despliegue": t,
                          "target_fuentes": ext.efecto_en_target(), "target": dem.efecto_en_target()}}


# ============================================================
# Interfaz del motor
# ============================================================

def preparar(params: dict | None = None, estado_dir=None) -> dict:
    """CONDICIÓN PREVIA, antes de la guardia: lanza la demanda de fondo."""
    return {"t": dem.ahora_iso(), "antes": dem.efecto_en_target(),
            "fondo": ram.lanzar_fondo("s40", _params(params))}


def inject(run_id: str, params: dict | None = None, estado_dir=None) -> dict:
    d = _d(estado_dir)
    p = _params(params)
    fondo = comprobar_antes()
    ctl.guardar_params(d, p)
    registro = {
        "run_id": run_id, "averia_id": AVERIA_ID, "nombre": NOMBRE,
        "cluster": CLUSTER, "namespace": NAMESPACE, "workload": WORKLOAD, "params": p,
        "antes": registro_efecto(), "fondo": ram.fondo_resumen(fondo),
        "t_inject": dem.ahora_iso(),
    }
    return colgar(d, registro)


def verificar_activa(estado_dir=None) -> dict:
    return presencia(_d(estado_dir))


def revert(estado_dir=None) -> str:
    """Cancela la reanudación pendiente, reanuda el registro y para la demanda. Idempotente."""
    return retirar("s40", estado_dir)


def verificar_retirada(estado_dir=None) -> dict:
    return retirada(estado_dir)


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
    return 0 if ram.probar(sys.modules[__name__], {}, args.base, args.duracion, "s40") else 1


if __name__ == "__main__":
    sys.exit(main())
