#!/usr/bin/env python3
"""
Avería 50 (fase A) · Nodo e infraestructura · Cluster caído.

Pilar: QoS. Acción que la arregla (HIPÓTESIS del Excel): MOVE_WORKLOAD o WAIT_NATIVE (a medir).
Fuentes: Ford10; Google-SRE; Gunawi16; Mutiny24. Requisito del Excel: «Un nodo por cluster:
medir si Karmada reubica».

QUÉ INYECTA (decidido por el autor el 10-12-2026; CLAUDE.md §7.1, «Averías 50–52»)
  Con un nodo por cluster, nodo caído = cluster caído. fog se AÍSLA DE LA RED: una cadena de
  iptables propia corta todo el tráfico de sus tarjetas físicas (enp0s3 y enp0s8), en los dos
  sentidos, salvo el SSH con management (por ahí entra y sale el motor). La red interna del nodo
  sigue intacta: los pods de fog siguen vivos, pero nadie llega a ellos. Desde fuera es un nodo
  apagado: la sonda, los clients, Prometheus y Karmada dejan de verlo.
  Un proceso desacoplado en fog (dead-man) quita el corte a los `PLAZO_DEADMAN_S` aunque el motor
  muera. Patrón de P0 (`evaluation/scenarios/s10_node_down.py`, que solo cortaba management;
  aquí no basta: los clients llegan a fog por Submariner). Detalles en `_infra.py`.

  Lo que NO se sabe aún (R31): si Karmada reubica algo (inferencia: no; las políticas del target y
  de la pasarela solo admiten fog y el controller-manager no tiene flags de failover), cuánto
  tarda todo en volver al quitar el corte y si Submariner y Lighthouse vuelven solos.

PERSISTENCIA: hasta_retirada. La retirada quita el corte y espera a que fog vuelva
(`_infra.esperar_vuelta`, plazo `PLAZO_VUELTA_S`): API de fog, sus 3 scrapes, nodo Ready, target
y pasarela disponibles, sus ServiceExports y las dos sondas con la QoS del portón.

SCRAPES_CORTADOS: todos los de fog (motor/salud.py): tras la inyección, que fog no tenga
métricas ES la avería; edge, cloud y management se siguen vigilando.

PRESENTE = las cadenas puestas en fog, su dead-man vivo y la API de fog inalcanzable desde
management. Sin demanda de fondo (decidido por el autor el 10-12-2026).

CLI (todos los subcomandos salvo `estado` tocan el testbed)
  python3 scenarios/s50_cluster_caido.py estado
  python3 scenarios/s50_cluster_caido.py probar --base 60 --observar 300
  python3 scenarios/s50_cluster_caido.py revert
"""

import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _control as ctl  # noqa: E402
import _demanda as dem  # noqa: E402
import _infra as infra  # noqa: E402
import _ram as ram  # noqa: E402

AVERIA_ID = 50
NOMBRE = "Cluster caído"
GRUPO = "Nodo e infraestructura"
PILAR = ["QoS"]
ACCION_HIPOTESIS = "MOVE_WORKLOAD o WAIT_NATIVE (a medir)"
PERSISTENCIA = "hasta_retirada"

CLUSTER = dem.CLUSTER
NAMESPACE = dem.NAMESPACE
WORKLOAD = dem.WORKLOAD
SONDA = dem.SONDA

T_MAX_SEGURIDAD_S = 900
SCRAPES_CORTADOS = {"fog": "todos"}

PLAZO_DEADMAN_S = infra.PLAZO_DEADMAN_S          # 1200 s
PLAZO_VUELTA_S = infra.PLAZO_VUELTA_S            # 600 s
PLAZO_EFECTO_S = 30                              # la API de fog tiene que dejar de contestar

PARAMS_POR_DEFECTO = {}

ESTADO_DIR_POR_DEFECTO = ram.estado_dir_por_defecto("s50")
FICHERO_REGISTRO = "inyecciones.jsonl"
FICHERO_VUELTA = "vuelta.json"

CORTE = infra.Corte(
    "P3-AISLAR",
    entrada=[f"-i IF -s {infra.IP_MANAGEMENT} -p tcp --dport {infra.PUERTO_SSH} -j RETURN",
             "-i IF -j DROP"],
    salida=[f"-o IF -d {infra.IP_MANAGEMENT} -p tcp --sport {infra.PUERTO_SSH} -j RETURN",
            "-o IF -j DROP"],
    marca="p3-restaurar-red")


def _d(estado_dir) -> Path:
    return dem.estado_dir(estado_dir, ESTADO_DIR_POR_DEFECTO)


def _params(params: dict | None) -> dict:
    p = {**PARAMS_POR_DEFECTO, **(params or {})}
    sobran = set(p) - set(PARAMS_POR_DEFECTO)
    if sobran:
        raise ValueError(f"parámetros desconocidos: {sorted(sobran)}")
    return p


def _esperar_efecto(plazo_s: float | None = None, cada_s: float = 2) -> dict:
    """La API de fog deja de contestar dos lecturas seguidas."""
    plazo_s = PLAZO_EFECTO_S if plazo_s is None else plazo_s
    t0, seguidas = time.monotonic(), 0
    while time.monotonic() - t0 < plazo_s:
        seguidas = seguidas + 1 if not infra.alcanzable() else 0
        if seguidas >= 2:
            return {"ok": True, "t_s": round(time.monotonic() - t0, 1)}
        time.sleep(cada_s)
    return {"ok": False, "t_s": round(time.monotonic() - t0, 1)}


# ============================================================
# Interfaz del motor
# ============================================================

def inject(run_id: str, params: dict | None = None, estado_dir=None) -> dict:
    d = _d(estado_dir)
    p = _params(params)
    antes = CORTE.estado()
    if not antes.get("ausente"):
        raise RuntimeError(f"quedan restos de un corte anterior en fog: {json.dumps(antes)}")
    if not infra.alcanzable():
        raise RuntimeError("la API de fog no contesta antes de inyectar")
    ctl.guardar_params(d, p)
    registro = {"run_id": run_id, "averia_id": AVERIA_ID, "nombre": NOMBRE, "cluster": CLUSTER,
                "params": p, "antes": infra.registro_efecto(), "t_inject": infra.ahora_iso()}
    try:
        registro["corte"] = CORTE.cortar(PLAZO_DEADMAN_S)
        registro["efecto"] = _esperar_efecto()
        if not registro["efecto"]["ok"]:
            registro["deshacer"] = CORTE.quitar()
            raise RuntimeError(f"la API de fog sigue contestando {PLAZO_EFECTO_S} s después "
                               "del corte: deshecho")
    finally:
        with open(d / FICHERO_REGISTRO, "a", encoding="utf-8") as f:
            f.write(json.dumps(registro, ensure_ascii=False, default=str) + "\n")
    return registro


def verificar_activa(estado_dir=None) -> dict:
    e = CORTE.estado()
    api = infra.alcanzable()
    return {"ok": bool(e.get("activo")) and not api,
            "evidencia": {"corte": e, "api_fog": api, **infra.registro_efecto()}}


def revert(estado_dir=None) -> str:
    """Quita el corte (y su dead-man) y espera a que fog vuelva. Idempotente."""
    q = CORTE.quitar()
    if not q["ok"]:
        raise RuntimeError(f"s50: no se pudo quitar el corte de fog: {json.dumps(q)}")
    v = infra.esperar_vuelta(PLAZO_VUELTA_S)
    if estado_dir is not None:
        (_d(estado_dir) / FICHERO_VUELTA).write_text(
            json.dumps(v, ensure_ascii=False, default=str), encoding="utf-8")
    return (f"s50: corte quitado (intentos {q['intentos']}) · "
            + (f"fog de vuelta en {v['t_s']} s" if v["ok"] else
               f"FOG NO HA VUELTO en {v['t_s']} s: {json.dumps(v['ultima'], default=str)[:400]}"))


def verificar_retirada(estado_dir=None) -> dict:
    """Sin corte ni dead-man en fog, y fog de vuelta (espera hasta 60 s más)."""
    e = CORTE.estado()
    v = infra.esperar_vuelta(60)
    return {"ok": bool(e.get("ausente")) and v["ok"], "evidencia": {"corte": e, "vuelta": v}}


# ============================================================
# Prueba (TOCA EL TESTBED)
# ============================================================

def probar(base_s: int, observar_s: int, cada_s: int = 15) -> bool:
    """base → inject → lecturas cada `cada_s` durante `observar_s` → revert (siempre), con el
    tiempo de vuelta."""
    import signal
    for s in (signal.SIGTERM, signal.SIGINT):
        signal.signal(s, ram._interrumpir)
    d = _d(None)
    run_id = f"s50-prueba-{time.strftime('%Y%m%d-%H%M%S')}"
    ok = True
    t0 = time.monotonic()
    try:
        while time.monotonic() - t0 < base_s:
            time.sleep(cada_s)
            print(json.dumps({"t_s": int(time.monotonic() - t0), "fase": "base",
                              **infra.registro_efecto()}, ensure_ascii=False, default=str),
                  flush=True)
        reg = inject(run_id, None, d)
        print(f"inyectada: {json.dumps({k: reg.get(k) for k in ('corte', 'efecto')}, default=str)}",
              flush=True)
        t1 = time.monotonic()
        while time.monotonic() - t1 < observar_s:
            time.sleep(cada_s)
            v = verificar_activa(d)
            ok = ok and v["ok"]
            print(json.dumps({"t_s": int(time.monotonic() - t1), "fase": "averia",
                              "activa": v["ok"], **v["evidencia"]}, ensure_ascii=False,
                             default=str), flush=True)
        if not ok:
            print("AVISO: la avería no estuvo presente en todas las lecturas", flush=True)
    except ram.Interrumpida as e:
        print(f"INTERRUMPIDA ({e}): se retira", flush=True)
        ok = False
    finally:
        for s in (signal.SIGTERM, signal.SIGINT):
            signal.signal(s, signal.SIG_IGN)
        print(revert(d), flush=True)
        r = verificar_retirada(d)
        print(f"retirada verificada={r['ok']} · "
              f"{json.dumps(r['evidencia'], ensure_ascii=False, default=str)[:1200]}", flush=True)
        ok = ok and r["ok"]
    return ok


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    sub = ap.add_subparsers(dest="modo", required=True)
    sub.add_parser("estado", help="solo lectura")
    p = sub.add_parser("probar", help="aislar fog y observar (TOCA EL TESTBED)")
    p.add_argument("--base", type=int, default=60)
    p.add_argument("--observar", type=int, default=300)
    sub.add_parser("revert", help="retirar (TOCA EL TESTBED)")
    args = ap.parse_args(argv)
    if args.modo == "estado":
        print(json.dumps({"corte": CORTE.estado(), "vuelta": infra.vuelta(),
                          **infra.registro_efecto()}, ensure_ascii=False, indent=2, default=str))
        return 0
    if args.modo == "revert":
        print(revert())
        res = verificar_retirada()
        print(json.dumps(res, ensure_ascii=False, indent=2, default=str))
        return 0 if res["ok"] else 1
    return 0 if probar(args.base, args.observar) else 1


if __name__ == "__main__":
    sys.exit(main())
