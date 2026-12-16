#!/usr/bin/env python3
"""
Avería 7 (fase A) · Demanda y carga · Sobrecarga del target vista solo en el client.

Pilar: Latencia. Acción que la arregla (HIPÓTESIS del Excel): SCALE_REPLICAS (target)
(Ghosh22; Zhou21). Según el criterio del 06-12-2026 (CLAUDE.md §7), la acción NO es requisito de
construcción: se mide en el paso 4.

CÓMO SE LEE (diseño aprobado el 06-12-2026: fallo gris)
  El target 0.2.x escribe los eventos de los clients (`"store": true`) en un almacén con un número
  fijo de conexiones: 8 × 100 ms = 80 escrituras/s por réplica (variables STORE_* del Deployment).
  Esperar una conexión no gasta CPU. Cuando la demanda de los clients pasa de esa capacidad, las
  peticiones hacen cola DENTRO del target: los clients ven latencia, timeouts y eventos
  descartados, mientras el target se ve sano desde fuera (CPU baja, sondas a /health bien, sin
  reinicios). Solo lo ve quien mira la experiencia del client (sus métricas en Prometheus, job
  `http-workload-client`). Cada réplica nueva trae su propio almacén: escalar suma capacidad.

QUÉ INYECTA (`inject()`; desde el 10-12-2026, decisión del autor tras R24c/R24d)
  El client de CLOUD sube a `tasa_rps_cloud` (120/s, 1,5 veces la capacidad) con
  `max_inflight_cloud` 200 eventos en vuelo, con `PUT /admin/config` (pieza común `_control.py`) y
  `ttl_s` de seguridad. El client de EDGE NO se toca: sigue a su tasa normal (un evento cada 5 s,
  por HTTPS a través de la pasarela TLS) y ve el mismo almacén saturado. Sin condición previa: la
  línea base ve los dos clients normales. La demanda del generador de s2 NO pasa por el almacén:
  s2–s5 no cambian.
  Antes (06-12 a 10-12-2026): los DOS clients a 60/s con su `max_inflight` normal (100). Con el
  client de edge por TLS (avería 33) dejó de funcionar (medido, R24c y R24d del 10-12-2026): a
  60/s el client de edge (límite 250m) se quedaba sin CPU con los apretones de manos TLS, la
  pasarela (250m) también, y la liveness reiniciaba el client de edge, que volvía a su demanda
  normal (la avería se retiraba sola). Con 200 en vuelo, el client de cloud por sí solo llena la
  cola del almacén como antes los dos con 100 cada uno.

MEDIDO el 06-12-2026 (target 0.2.1, 240 s, 60/s por client): la cola del almacén se llena (8 en
uso + ~200 esperando) y, como la espera (200 / 80 = 2,5 s) pasa del timeout de los clients (2 s),
el target sirve peticiones que su client ya ha abandonado: los clients pasan a entregar el 0–17 %
(~37 timeouts/s y ~21 respuestas 503/s cada uno, latencia media ~1,3 s). Mientras, el target se
ve sano: sondas al 90–100 % con 148–173 ms (en reposo ~130 ms), sin reinicios, CPU 0,5–0,7 del
límite. O sea, el colapso es total para los clients y solo se ve desde ellos (y en el log del
target, como respuestas 503).

PERSISTENCIA: hasta_retirada. Ni la demanda ni el almacén dependen de ninguna acción. Un pod nuevo de
un client arranca con su demanda normal.

CLI (TODOS los subcomandos salvo `estado` tocan el testbed)
  python3 scenarios/s7_sobrecarga_vista_en_client.py estado
  python3 scenarios/s7_sobrecarga_vista_en_client.py probar --duracion 300 [--tasa 120] [--en-vuelo 200]
  python3 scenarios/s7_sobrecarga_vista_en_client.py revert
"""

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _control as ctl  # noqa: E402
import _demanda as dem  # noqa: E402

AVERIA_ID = 7
NOMBRE = "Sobrecarga del target vista solo en el client"
GRUPO = "Demanda y carga"
PILAR = ["Latencia"]
ACCION_HIPOTESIS = "SCALE_REPLICAS (target)"
PERSISTENCIA = "hasta_retirada"

CLUSTER = dem.CLUSTER
NAMESPACE = dem.NAMESPACE
WORKLOAD = dem.WORKLOAD
SONDA = dem.SONDA

T_MAX_SEGURIDAD_S = 900
PRINCIPAL = "cloud"      # el client que lleva la carga (clave de _control.CLIENTES); edge no se toca
PARAMS_POR_DEFECTO = {"tasa_rps_cloud": 120, "max_inflight_cloud": 200, "t_max_s": T_MAX_SEGURIDAD_S}

ESTADO_DIR_POR_DEFECTO = Path.home() / ".cache" / "p3" / "averias" / "s7"
FICHERO_REGISTRO = "inyecciones.jsonl"


def _d(estado_dir) -> Path:
    return dem.estado_dir(estado_dir, ESTADO_DIR_POR_DEFECTO)


def _params(params: dict | None) -> dict:
    return {**PARAMS_POR_DEFECTO, **(params or {})}


def _cambios(p: dict) -> dict:
    return {"rate_rps": float(p["tasa_rps_cloud"]), "max_inflight": int(p["max_inflight_cloud"])}


def _evidencia() -> dict:
    return {"clients": ctl.metricas_clients(), "almacen": ctl.target_store(),
            "target_registro": dem.efecto_en_target()}


# ============================================================
# Interfaz del motor
# ============================================================

def inject(run_id: str, params: dict | None = None, estado_dir=None) -> dict:
    d = _d(estado_dir)
    p = _params(params)
    registro = {
        "run_id": run_id, "averia_id": AVERIA_ID, "nombre": NOMBRE,
        "cluster": CLUSTER, "namespace": NAMESPACE, "workload": WORKLOAD, "params": p,
        "antes": _evidencia(), "t_inject": dem.ahora_iso(),
    }
    estado = ctl.client_config(PRINCIPAL, _cambios(p), ttl_s=p["t_max_s"])
    registro["config_clients"] = {PRINCIPAL: estado}
    if not ctl.config_aplicada(estado, _cambios(p)):
        ctl.client_reset(PRINCIPAL)
        raise RuntimeError(f"no se pudo subir la demanda del client de {PRINCIPAL}: {estado}")
    ctl.guardar_params(d, p)
    with open(d / FICHERO_REGISTRO, "a", encoding="utf-8") as f:
        f.write(json.dumps(registro, ensure_ascii=False) + "\n")
    return registro


def verificar_activa(estado_dir=None) -> dict:
    """PRESENTE = el client de cloud (todas sus réplicas) sigue con la demanda alta. El de edge no
    cuenta: no se toca."""
    p = ctl.leer_params(_d(estado_dir), PARAMS_POR_DEFECTO)
    estados = {c: ctl.client_config(c) for c in ctl.CLIENTES}
    return {"ok": ctl.config_aplicada(estados[PRINCIPAL], _cambios(p)),
            "evidencia": {"config_clients": estados, **_evidencia()}}


def revert(estado_dir=None) -> str:
    """Devuelve los dos clients a su demanda normal (también el de edge, aunque `inject()` ya no lo
    toca: así se retira igual una avería inyectada con la versión anterior). Idempotente."""
    partes = []
    for c in ctl.CLIENTES:
        e = ctl.client_reset(c)
        partes.append(f"{c}: " + ("normal" if ctl.en_defecto(e) and e else f"SIN DEVOLVER {e}"))
    return "s7: " + " · ".join(partes)


def verificar_retirada(estado_dir=None) -> dict:
    estados = {c: ctl.client_config(c) for c in ctl.CLIENTES}
    return {"ok": all(ctl.en_defecto(e) for e in estados.values()),
            "evidencia": {"config_clients": estados, **_evidencia()}}


# ============================================================
# Pruebas manuales
# ============================================================

def probar(duracion_s: int, tasa: int | None = None, estado_dir=None,
           en_vuelo: int | None = None) -> bool:
    d = _d(estado_dir)
    run_id = f"s7-prueba-{datetime.now():%Y%m%d-%H%M%S}"
    params = {k: v for k, v in (("tasa_rps_cloud", tasa), ("max_inflight_cloud", en_vuelo)) if v}
    params = params or None
    ok = True
    try:
        print(f"antes: {json.dumps(_evidencia(), ensure_ascii=False)}", flush=True)
        reg = inject(run_id, params, d)
        pp = _params(params)
        print(f"inyectada · client de {PRINCIPAL} a {pp['tasa_rps_cloud']}/s con "
              f"{pp['max_inflight_cloud']} en vuelo", flush=True)

        def v(dd):
            r = verificar_activa(dd)
            r["evidencia"].pop("config_clients", None)
            alm = r["evidencia"].pop("almacen", [])
            r["evidencia"]["almacen"] = [(a.get("in_use"), a.get("waiting")) for a in alm]
            return r
        filas = dem.vigilar(v, d, duracion_s)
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
    p.add_argument("--tasa", type=int, default=None, help="eventos/s del client de cloud")
    p.add_argument("--en-vuelo", type=int, default=None, help="max_inflight del client de cloud")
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
        return 0 if probar(args.duracion, args.tasa, args.estado_dir, args.en_vuelo) else 1
    return 2


if __name__ == "__main__":
    sys.exit(main())
