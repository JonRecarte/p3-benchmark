#!/usr/bin/env python3
"""
Avería 9 (fase A) · Demanda y carga · Cliente desbocado que inunda el target.

Pilar: QoS, Latencia. Acción que la arregla (HIPÓTESIS del Excel): ISOLATE_WORKLOAD (cliente
culpable) (Yan25; Huang22). Según el criterio del 06-12-2026 (CLAUDE.md §7), la acción NO es
requisito de construcción: se mide en el paso 4.

CÓMO SE LEE (diseño aprobado el 06-12-2026)
  El testbed tiene dos clients de la misma aplicación: `http-workload-client` en edge y
  `http-workload-client-cloud` en cloud (permanente desde el 06-12-2026, mismo comportamiento: un
  evento cada 5 s). En s9 el de cloud se desboca (p. ej., un bucle sin pausa tras un fallo de
  configuración): pasa a enviar a `tasa_rps` (400/s) sin esperar a nadie. El target se satura, todos
  sus usuarios lo sufren (el client de edge pierde sus eventos, las sondas se degradan) y el
  culpable se puede identificar: sus métricas de envío y la IP de origen en el log del target.

QUÉ INYECTA (`inject()`)
  `PUT /admin/config` en el client de cloud (pieza común `_control.py`): `rate_rps` (400/s) y
  `max_inflight` (200 eventos en vuelo), con `ttl_s` de seguridad (vuelve solo a lo normal aunque
  el motor muera). Sin condición previa: la línea base ve los dos clients normales.

INTENSIDAD (medido el 06-12-2026, target 0.2.1, 240–300 s por prueba). Lo que decide es cuántos
eventos deja en vuelo el client desbocado:
  · 100 (su valor normal): se limita solo (~70 envíos/s, 100 en vuelo / 1,4 s). El almacén se
    llena y el client de edge pasa de ~0,1 s a ~1,4 s de latencia pero entrega el 100 %; CPU del
    target 0,28–0,37 y sondas al 100 %. Es un «vecino ruidoso», no una inundación.
  · 200 (VALOR POR DEFECTO): las peticiones que el client abandona a los 2 s siguen en la cola del
    almacén (hasta 5 s) y él ya ha enviado otras: la cola se desborda y el target responde 503 en
    bucle (130–210/s). Client de cloud: 210–280 intentos/s, 0 % entregado; client de edge: 0 %
    entregado; CPU del target 0,55–0,97; sondas al 0 % desde ~75 s. Sin reinicios en 240 s.
  · 300: lo mismo, y a los ~5 min el kubelet reinició el target por la liveness (memoria máx.
    45 MiB: no fue un OOM). El reinicio no retira la avería: el client sigue desbocado.
  Con 200 un reinicio del target por la liveness es posible en un run largo; si ocurre, queda
  registrado y forma parte de lo que verían en un sistema real (la víctima reiniciada mientras
  el culpable sigue).

PERSISTENCIA: hasta_retirada. La avería no depende de ninguna acción. Si alguien borra o reinicia el
pod del client de cloud, el pod nuevo arranca con los valores normales: eso ES aislar o reiniciar
al culpable, y la avería deja de estar presente.

CLI (TODOS los subcomandos salvo `estado` tocan el testbed)
  python3 scenarios/s9_cliente_desbocado.py estado
  python3 scenarios/s9_cliente_desbocado.py probar --duracion 300 [--tasa 400] [--max-inflight 200]
  python3 scenarios/s9_cliente_desbocado.py revert
"""

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _control as ctl  # noqa: E402
import _demanda as dem  # noqa: E402

AVERIA_ID = 9
NOMBRE = "Cliente desbocado que inunda el target"
GRUPO = "Demanda y carga"
PILAR = ["QoS", "Latencia"]
ACCION_HIPOTESIS = "ISOLATE_WORKLOAD (cliente culpable)"
PERSISTENCIA = "hasta_retirada"

CLUSTER = dem.CLUSTER
NAMESPACE = dem.NAMESPACE
WORKLOAD = dem.WORKLOAD
SONDA = dem.SONDA
CULPABLE = "cloud"                     # clave de _control.CLIENTES

T_MAX_SEGURIDAD_S = 900
PARAMS_POR_DEFECTO = {"tasa_rps": 400, "max_inflight": 200, "t_max_s": T_MAX_SEGURIDAD_S}

ESTADO_DIR_POR_DEFECTO = Path.home() / ".cache" / "p3" / "averias" / "s9"
FICHERO_REGISTRO = "inyecciones.jsonl"


def _d(estado_dir) -> Path:
    return dem.estado_dir(estado_dir, ESTADO_DIR_POR_DEFECTO)


def _params(params: dict | None) -> dict:
    return {**PARAMS_POR_DEFECTO, **(params or {})}


def _cambios(p: dict) -> dict:
    return {"rate_rps": float(p["tasa_rps"]), "max_inflight": int(p["max_inflight"])}


def _evidencia() -> dict:
    return {"clients": ctl.metricas_clients(), "target_registro": dem.efecto_en_target()}


# ============================================================
# Interfaz del motor
# ============================================================

def inject(run_id: str, params: dict | None = None, estado_dir=None) -> dict:
    d = _d(estado_dir)
    p = _params(params)
    registro = {
        "run_id": run_id, "averia_id": AVERIA_ID, "nombre": NOMBRE,
        "cluster": CLUSTER, "namespace": NAMESPACE, "workload": WORKLOAD, "params": p,
        "culpable": ctl.CLIENTES[CULPABLE][:2], "antes": _evidencia(), "t_inject": dem.ahora_iso(),
    }
    estado = ctl.client_config(CULPABLE, _cambios(p), ttl_s=p["t_max_s"])
    registro["config_culpable"] = estado
    if not ctl.config_aplicada(estado, _cambios(p)):
        ctl.client_reset(CULPABLE)
        raise RuntimeError(f"no se pudo desbocar el client de {CULPABLE}: {estado}")
    ctl.guardar_params(d, p)
    with open(d / FICHERO_REGISTRO, "a", encoding="utf-8") as f:
        f.write(json.dumps(registro, ensure_ascii=False) + "\n")
    return registro


def verificar_activa(estado_dir=None) -> dict:
    """PRESENTE = todas las réplicas del client de cloud (al menos una) siguen desbocadas."""
    p = ctl.leer_params(_d(estado_dir), PARAMS_POR_DEFECTO)
    estado = ctl.client_config(CULPABLE)
    return {"ok": ctl.config_aplicada(estado, _cambios(p)),
            "evidencia": {"config_culpable": estado, **_evidencia()}}


def revert(estado_dir=None) -> str:
    """Devuelve el client de cloud a sus valores normales. Idempotente."""
    estado = ctl.client_reset(CULPABLE)
    if not estado:
        return f"s9: no hay pods del client de {CULPABLE}"
    return (f"s9: client de {CULPABLE} " +
            ("en valores normales" if ctl.en_defecto(estado) else f"SIN DEVOLVER: {estado}"))


def verificar_retirada(estado_dir=None) -> dict:
    estado = ctl.client_config(CULPABLE)
    return {"ok": ctl.en_defecto(estado),
            "evidencia": {"config_culpable": estado, **_evidencia()}}


# ============================================================
# Pruebas manuales
# ============================================================

def vigilar_clients(verificar, d: Path, duracion_s: int) -> list:
    """Como `_demanda.vigilar`, pero con lo que vive cada client."""
    def v(dd):
        r = verificar(dd)
        r["evidencia"].pop("config_culpable", None)
        return r
    filas = []
    for fila in dem.vigilar(v, d, duracion_s, cada_s=15):
        filas.append(fila)
    return filas


def probar(duracion_s: int, tasa: int | None = None, max_inflight: int | None = None,
           estado_dir=None) -> bool:
    d = _d(estado_dir)
    run_id = f"s9-prueba-{datetime.now():%Y%m%d-%H%M%S}"
    params = {k: v for k, v in (("tasa_rps", tasa), ("max_inflight", max_inflight)) if v} or None
    ok = True
    try:
        print(f"antes: {json.dumps(_evidencia(), ensure_ascii=False)}", flush=True)
        reg = inject(run_id, params, d)
        print(f"inyectada · {[(e['pod'], e.get('config', {}).get('rate_rps')) for e in reg['config_culpable']]}",
              flush=True)
        filas = vigilar_clients(verificar_activa, d, duracion_s)
        ok = all(f["activa"] for f in filas)
        if not ok:
            print("AVISO: la avería no estuvo presente en todas las lecturas", flush=True)
    finally:
        print(revert(d), flush=True)
        r = verificar_retirada(d)
        print(f"retirada verificada={r['ok']}", flush=True)
        ok = ok and r["ok"]
    print("PRUEBA", "OK" if ok else "FALLIDA", flush=True)
    return ok


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    sub = ap.add_subparsers(dest="modo", required=True)
    e = sub.add_parser("estado", help="solo lectura")
    p = sub.add_parser("probar", help="inyectar, vigilar y retirar (TOCA EL TESTBED)")
    p.add_argument("--duracion", type=int, default=300)
    p.add_argument("--tasa", type=int, default=None)
    p.add_argument("--max-inflight", type=int, default=None)
    r = sub.add_parser("revert", help="retirar")
    for x in (e, p, r):
        x.add_argument("--estado-dir", default=None)
    args = ap.parse_args(argv)
    if args.modo == "estado":
        print(json.dumps({"config": {c: ctl.client_config(c) for c in ctl.CLIENTES},
                          **_evidencia()}, ensure_ascii=False, indent=2))
        return 0
    if args.modo == "revert":
        print(revert(args.estado_dir))
        res = verificar_retirada(args.estado_dir)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0 if res["ok"] else 1
    if args.modo == "probar":
        return 0 if probar(args.duracion, args.tasa, args.max_inflight, args.estado_dir) else 1
    return 2


if __name__ == "__main__":
    sys.exit(main())
