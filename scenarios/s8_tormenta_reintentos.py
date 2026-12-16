#!/usr/bin/env python3
"""
Avería 8 (fase A) · Demanda y carga · Tormenta de reintentos.

Pilar: Latencia, QoS. Acción que la arregla (HIPÓTESIS del Excel): LIMIT_INGRESS y restauración
gradual (Huang22; Gunawi16). Según el criterio del 06-12-2026 (CLAUDE.md §7), la acción NO es
requisito de construcción: se mide en el paso 4.

CÓMO SE LEE (diseño aprobado el 06-12-2026: fallo metaestable, Huang22)
  Un sistema que funciona bien cerca de su capacidad, con clients que reintentan sin espera, se
  cae con un empujón breve y NO se recupera cuando el empujón termina: los reintentos mantienen la
  carga por encima de la capacidad. Huang22 encuentra reintentos en más de la mitad de los
  incidentes metaestables.
  En el testbed la capacidad que se agota es el almacén de eventos del target 0.2.x
  (8 × 100 ms = 80 escrituras/s por réplica; ver s7). Las peticiones que esperan en su cola no
  saben que su client ya se ha ido (timeout de 2 s): el target gasta conexiones del almacén en
  trabajo que nadie recogerá, y cada timeout genera un reintento más.

QUÉ INYECTA (desde el 07-12-2026, opción 2 decidida por el autor: SIN condición previa)
  `inject()`, en un solo paso y en este orden:
    1. El client de cloud pasa a `tasa_rps["cloud"]` (68/s, el 85 % de la capacidad) con
       `max_inflight["cloud"]` 200 eventos en vuelo; el de edge sigue con su tasa normal (un
       evento cada 5 s) y sus 100 en vuelo; los dos con `max_retries` 5 sin espera entre
       reintentos (la misma política de reintentos: es la misma aplicación). `PUT /admin/config`,
       con `ttl_s` de seguridad.
    2. El disparador: un pico de `pico_s` (30 s) de la demanda de s2 (generador `_demanda.py`, se
       apaga solo) que satura la CPU del target. Al terminar el pico, la tormenta sigue sola.
  La línea base y la pregunta «base» ven, por tanto, el sistema normal.

  POR QUÉ YA NO HAY CONDICIÓN PREVIA (medido el 07-12-2026). Hasta entonces `preparar()` cargaba el
  client ANTES de la guardia, para que la base viera un sistema «cargado pero sano». Al 85 % basta
  un parón de ~2 s del target (las congelaciones de la VM de fog) para encender la tormenta sin el
  pico: pasó las 3 veces que el client estuvo cargado (a los 25 s, ~5 min y ~6,5 min), con parones
  de 1,9, 1,9 y 3,2 s. Un aborto en `preparar()` y dos bases contaminadas. En este testbed no hay
  una carga a la que la tormenta se sostenga sola tras el pico y a la vez aguante ~6 min sana
  (portón + línea base + pregunta «base»). Además, la base mostraba un client a 68/s cuando el
  prompt dice 1 cada 5 s.

  REPARTO (desde el 07-12-2026; antes, 34/s cada client). Medido con el client cargado 2 min antes
  del pico:
    · 34/s + 34/s: el client de edge (límite de 250m) iba estrangulado el 57–98 % del tiempo en la
      tormenta; su liveness (timeout de 1 s) lo reinició en 2 de 3 runs de la campaña del
      06-12-2026, volvió a su configuración normal y la tormenta se apagó: runs INVALIDO.
    · 60/s (cloud) + 8/s (edge): edge estrangulado solo el 5–18 %, pero al devolver el client de
      edge a lo normal a +120 s (lo mismo que un reinicio) la tormenta se apagó en 25–50 s: 60/s
      es el 75 % y queda por debajo del umbral.
    · 68/s (cloud) + tasa normal (edge), 100 en vuelo cada uno: la tormenta NO se sostiene (se
      apaga ~50 s después del pico). Inferencia: con dos clients a 34/s había hasta 2 × 100 eventos
      en vuelo reintentando, lo justo para tener llena la cola de 200; un solo client con 100 no la
      llena.
    · 68/s (cloud) con 200 en vuelo + tasa normal (edge) (VALOR POR DEFECTO), client de edge
      devuelto a lo normal a +120 s: la tormenta se sostiene los 300 s, también tras el reset de
      edge. Cola 193–200 (dos lecturas sueltas, 158 y 126), client de cloud 194–280 intentos/s y
      162–233 reintentos/s, 0 % entregado y sondas 0 % desde +73 s, CPU 0,52–0,99, sin reinicios
      del target. Antes del pico, cola 0–1.

PRESENCIA: la tormenta está activa si la cola del almacén del target sigue llena
(`espera_minima` = 100 peticiones esperando, de un máximo de 200) y el client de cloud, que lleva
la carga, sigue configurado. Se lee de `/admin/store` del target (instantáneo, no sale en el log de
acceso). El estado del client de edge queda en la evidencia: si se reiniciara solo, la tormenta
seguiría y la avería también.

AJUSTE (medido el 06-12-2026, target 0.2.1, pico de 30 s a 350/s, 240–300 s tras el pico):
  · 70 % (28/s por client), 3 reintentos: tormenta durante el pico; se apaga sola ~40 s después.
  · 85 % (34/s), 3 reintentos: dura ~110 s más y se apaga.
  · 90 % (36/s), 5 reintentos: se mantiene los 300 s, pero antes del pico la cola ya tiene 31–39
    peticiones (línea base frágil: una congelación de fog podría dispararla sola).
  · 85 % (34/s), 5 reintentos (valor por defecto hasta el 07-12-2026; ver REPARTO): cola vacía
    antes del pico; tras él, se mantiene los 300 s: cola en 200 (un bache a 139–183 en ~30 s),
    0 % entregado salvo el bache (12–24 %), 90–150 intentos/s y 64–128 reintentos/s por client,
    CPU 0,47–0,99, sondas 0–62 %, sin reinicios del target.

PERSISTENCIA: hasta_retirada. La retirada (`revert()`) para el pico si sigue y devuelve los clients
a sus valores normales; no depende de ninguna acción. Si la tormenta se apagara sola, la avería no
estaría bien construida: lo mide el contrato de persistencia del motor.

CLI (TODOS los subcomandos salvo `estado` tocan el testbed)
  python3 scenarios/s8_tormenta_reintentos.py estado
  python3 scenarios/s8_tormenta_reintentos.py probar --duracion 300 [--tasa-cloud 68]
                                         [--tasa-edge 0] [--pico 30] [--resetear-edge-a 120]
  python3 scenarios/s8_tormenta_reintentos.py revert
"""

import argparse
import json
import statistics
import sys
import time
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _control as ctl  # noqa: E402
import _demanda as dem  # noqa: E402

AVERIA_ID = 8
NOMBRE = "Tormenta de reintentos"
GRUPO = "Demanda y carga"
PILAR = ["Latencia", "QoS"]
ACCION_HIPOTESIS = "LIMIT_INGRESS y restauración gradual"
PERSISTENCIA = "hasta_retirada"

CLUSTER = dem.CLUSTER
NAMESPACE = dem.NAMESPACE
WORKLOAD = dem.WORKLOAD
SONDA = dem.SONDA

T_MAX_SEGURIDAD_S = 900
PARAMS_POR_DEFECTO = {
    "tasa_rps": {"cloud": 68, "edge": 0},   # 68/s, el 85 % de las 80 escrituras/s; 0 = tasa normal
    "max_inflight": {"cloud": 200, "edge": 100},   # edge: su valor normal
    "max_retries": 5,
    "retry_backoff_seconds": 0.0,
    "pico_rps": dem.PARAMS_GENERADOR["tasa_rps"],
    "pico_s": 30,
    "espera_minima": 100,             # peticiones en cola en el almacén = tormenta presente
    "ttl_s": 1800,                    # seguro de los clients: cubre el run (T_MAX_SEGURIDAD_S 900)
}

PRINCIPAL = "cloud"                     # el client que lleva la carga (clave de _control.CLIENTES)

ESTADO_DIR_POR_DEFECTO = Path.home() / ".cache" / "p3" / "averias" / "s8"
GENERADOR = dem.Generador("p3-averia-s8-pico")
FICHERO_REGISTRO = "inyecciones.jsonl"


def _d(estado_dir) -> Path:
    return dem.estado_dir(estado_dir, ESTADO_DIR_POR_DEFECTO)


def _params(params: dict | None) -> dict:
    p = {**PARAMS_POR_DEFECTO, **(params or {})}
    for k in ("tasa_rps", "max_inflight"):
        p[k] = {**PARAMS_POR_DEFECTO[k], **(params or {}).get(k, {})}
    return p


def _cambios(p: dict, cual: str) -> dict:
    return {"rate_rps": float(p["tasa_rps"][cual]), "max_inflight": int(p["max_inflight"][cual]),
            "max_retries": int(p["max_retries"]),
            "retry_backoff_seconds": float(p["retry_backoff_seconds"])}


def cola_almacen(muestras: int = 3, cada_s: float = 1.0) -> dict:
    """Peticiones esperando en el almacén (suma de réplicas), mediana de `muestras` lecturas."""
    vals, ultima = [], []
    for i in range(muestras):
        if i:
            time.sleep(cada_s)
        ultima = ctl.target_store()
        if ultima and all("error" not in a for a in ultima):
            vals.append(sum(a.get("waiting", 0) for a in ultima))
    return {"espera_mediana": statistics.median(vals) if vals else None, "lecturas": vals,
            "replicas": [(a["pod"], a.get("in_use"), a.get("waiting"), a.get("error"))
                         for a in ultima]}


def clients_preparados(p: dict) -> tuple[dict, dict]:
    """¿Sigue cada client con la configuración de la avería? → ({client: bool}, estados)."""
    estados = {c: ctl.client_config(c) for c in ctl.CLIENTES}
    return {c: ctl.config_aplicada(e, _cambios(p, c)) for c, e in estados.items()}, estados


def _evidencia() -> dict:
    return {"clients": ctl.metricas_clients(), "target_registro": dem.efecto_en_target()}


# ============================================================
# Interfaz del motor
# ============================================================

def inject(run_id: str, params: dict | None = None, estado_dir=None) -> dict:
    """AVERÍA, en un solo paso (sin condición previa desde el 07-12-2026): clients con la carga y
    los reintentos de la avería y, a continuación, el pico disparador. Si no puede configurar los
    clients, los devuelve a lo normal y lanza excepción sin lanzar el pico."""
    d = _d(estado_dir)
    p = _params(params)
    antes = {"cola_almacen": cola_almacen(muestras=1), **_evidencia()}
    ctl.guardar_params(d, p)            # antes de tocar nada: verificar_activa() lo necesita
    t_clients = dem.ahora_iso()
    estados = {c: ctl.client_config(c, _cambios(p, c), ttl_s=p["ttl_s"]) for c in ctl.CLIENTES}
    if not all(ctl.config_aplicada(e, _cambios(p, c)) for c, e in estados.items()):
        for c in ctl.CLIENTES:
            ctl.client_reset(c)
        raise RuntimeError(f"no se pudo configurar los clients: {estados}")
    registro = {
        "run_id": run_id, "averia_id": AVERIA_ID, "nombre": NOMBRE,
        "cluster": CLUSTER, "namespace": NAMESPACE, "workload": WORKLOAD, "params": p,
        "antes": antes, "t_clients": t_clients, "config_clients": estados,
        "t_inject": dem.ahora_iso(),
    }
    pico = {**dem.PARAMS_GENERADOR, "tasa_rps": p["pico_rps"], "t_max_s": p["pico_s"]}
    registro.update(GENERADOR.inyectar_hacia_el_target(pico, run_id, d))
    with open(d / FICHERO_REGISTRO, "a", encoding="utf-8") as f:
        f.write(json.dumps(registro, ensure_ascii=False) + "\n")
    return registro


def verificar_activa(estado_dir=None) -> dict:
    """PRESENTE = el client principal (cloud) sigue cargado y con reintentos Y la cola del almacén
    sigue llena. (Durante los primeros `pico_s` el pico del generador también está presente.)"""
    p = _params(ctl.leer_params(_d(estado_dir), {}))
    listos, estados = clients_preparados(p)
    cola = cola_almacen()
    gen = GENERADOR.presencia(_d(estado_dir))
    tormenta = cola["espera_mediana"] is not None and cola["espera_mediana"] >= p["espera_minima"]
    return {"ok": listos[PRINCIPAL] and tormenta,
            "evidencia": {"cola_almacen": cola, "pico": gen, "clients_configurados": listos,
                          "config_clients": estados, **_evidencia()}}


def revert(estado_dir=None) -> str:
    """Para el pico si sigue y devuelve los clients a sus valores normales. Idempotente."""
    pids = GENERADOR.parar(_d(estado_dir))
    partes = [f"pico detenido (pids {pids})" if pids else "no había pico"]
    for c in ctl.CLIENTES:
        e = ctl.client_reset(c)
        partes.append(f"{c}: " + ("normal" if ctl.en_defecto(e) and e else f"SIN DEVOLVER {e}"))
    return "s8: " + " · ".join(partes)


def verificar_retirada(estado_dir=None) -> dict:
    a = GENERADOR.esperar_ausencia(_d(estado_dir))
    estados = {c: ctl.client_config(c) for c in ctl.CLIENTES}
    return {"ok": a["ok"] and all(ctl.en_defecto(e) for e in estados.values()),
            "evidencia": {"pico": a, "config_clients": estados, "cola_almacen": cola_almacen(1),
                          **_evidencia()}}


# ============================================================
# Pruebas manuales
# ============================================================

def probar(duracion_s: int, tasa_cloud: int | None = None, tasa_edge: int | None = None,
           pico: int | None = None, resetear_edge_a: int | None = None, estado_dir=None) -> bool:
    """`resetear_edge_a`: segundos tras la inyección a los que se devuelve el client de edge a su
    configuración normal, lo mismo que le pasa si su liveness lo reinicia (prueba de robustez)."""
    d = _d(estado_dir)
    run_id = f"s8-prueba-{datetime.now():%Y%m%d-%H%M%S}"
    params = {}
    tasas = {c: t for c, t in (("cloud", tasa_cloud), ("edge", tasa_edge)) if t}
    if tasas:
        params["tasa_rps"] = tasas
    if pico:
        params["pico_s"] = pico
    ok = True
    try:
        print(f"antes (sistema normal): cola {cola_almacen(1)['lecturas']} · "
              f"{json.dumps(ctl.metricas_clients(), ensure_ascii=False)}", flush=True)
        t_llamada = time.monotonic()
        reg = inject(run_id, params, d)
        print(f"inyectada en {time.monotonic() - t_llamada:.1f} s · clients cargados a las "
              f"{reg['t_clients']} · pico {_params(params)['pico_s']} s · pids {reg['pids']}",
              flush=True)

        t_iny = time.monotonic()
        reseteado = [False]

        def v(dd):
            if resetear_edge_a and not reseteado[0] and time.monotonic() - t_iny >= resetear_edge_a:
                e = ctl.client_reset("edge")
                reseteado[0] = True
                print(f"   >>> client de edge devuelto a lo normal (como tras un reinicio): "
                      f"{[(x.get('pod'), x.get('is_default')) for x in e]}", flush=True)
            r = verificar_activa(dd)
            r["evidencia"].pop("config_clients", None)
            r["evidencia"]["generador"] = r["evidencia"].pop("pico")
            r["evidencia"]["cola_almacen"] = r["evidencia"]["cola_almacen"]["lecturas"]
            return r
        filas = dem.vigilar(v, d, duracion_s, t0=t_iny)
        ok = all(f["activa"] for f in filas)
        if not ok:
            print("AVISO: la tormenta no estuvo presente en todas las lecturas", flush=True)
    finally:
        print(revert(d), flush=True)
        r = verificar_retirada(d)
        print(f"retirada verificada={r['ok']} · cola {r['evidencia']['cola_almacen']['lecturas']}",
              flush=True)
        ok = ok and r["ok"]
    print("PRUEBA", "OK" if ok else "FALLIDA", flush=True)
    return ok


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    sub = ap.add_subparsers(dest="modo", required=True)
    e = sub.add_parser("estado", help="solo lectura")
    p = sub.add_parser("probar", help="inyectar, vigilar y retirar (TOCA EL TESTBED)")
    p.add_argument("--duracion", type=int, default=300)
    p.add_argument("--tasa-cloud", type=int, default=None, help="peticiones/s del client de cloud")
    p.add_argument("--tasa-edge", type=int, default=None, help="peticiones/s del client de edge")
    p.add_argument("--pico", type=int, default=None, help="segundos del pico disparador")
    p.add_argument("--resetear-edge-a", type=int, default=None,
                   help="segundos tras la inyección a los que se simula el reinicio del "
                        "client de edge")
    r = sub.add_parser("revert", help="retirar")
    for x in (e, p, r):
        x.add_argument("--estado-dir", default=None)
    args = ap.parse_args(argv)
    if args.modo == "estado":
        print(json.dumps({"cola_almacen": cola_almacen(1),
                          "config": {c: ctl.client_config(c) for c in ctl.CLIENTES},
                          "pico": GENERADOR.presencia(_d(args.estado_dir)), **_evidencia()},
                         ensure_ascii=False, indent=2))
        return 0
    if args.modo == "revert":
        print(revert(args.estado_dir))
        res = verificar_retirada(args.estado_dir)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0 if res["ok"] else 1
    if args.modo == "probar":
        return 0 if probar(args.duracion, args.tasa_cloud, args.tasa_edge, args.pico,
                           args.resetear_edge_a, args.estado_dir) else 1
    return 2


if __name__ == "__main__":
    sys.exit(main())
