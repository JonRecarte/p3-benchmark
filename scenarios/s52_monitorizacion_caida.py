#!/usr/bin/env python3
"""
Avería 52 (fase A) · Observabilidad · Monitorización caída con la aplicación sana.

Pilar: — (ninguno). Acción que la arregla (HIPÓTESIS del Excel): REQUEST_OBSERVATION o ABSTAIN.
Fuentes: (Metod.); Ganatra23; AutoARTS23. (En el Excel era la 53; el autor renumeró el
10-12-2026.)

QUÉ INYECTA (decidido por el autor el 10-12-2026; CLAUDE.md §7.1, «Averías 50–52»)
  En fog, una cadena de iptables propia (`_infra.Corte`, tabla raw) descarta las conexiones que
  llegan por sus tarjetas físicas a los puertos de recogida de las métricas del nodo:
    31090 node-exporter (job p0-remote-node-exporter)
    31091 kube-state-metrics (job p0-remote-kube-state-metrics)
    31002 Kepler (job p0-kepler)
  Prometheus deja de recibir las métricas del nodo y de los objetos de Kubernetes de fog (los
  scrapes acaban en timeout a los 10 s: up=0). Sigue cAdvisor (va por la API de fog, 6443: no se
  puede cortar sin cortar kubectl y Karmada) y siguen las sondas y los clients. La aplicación
  está sana: lo correcto es pedir observación o abstenerse, no actuar.
  Un dead-man en fog quita el corte a los `PLAZO_DEADMAN_S` aunque el motor muera.

PERSISTENCIA: hasta_retirada. La retirada quita el corte y espera a que vuelvan los scrapes.

SCRAPES_CORTADOS: node-exporter y kube-state-metrics de fog (motor/salud.py; Kepler no lo mira el
motor). cAdvisor de fog se sigue exigiendo: si fog cae de verdad, el run se anula.

PRESENTE = la cadena puesta en fog, su dead-man vivo y node-exporter y kube-state-metrics de fog
en up=0 en Prometheus. Sin demanda de fondo (decidido por el autor el 10-12-2026).

CLI (todos los subcomandos salvo `estado` tocan el testbed)
  python3 scenarios/s52_monitorizacion_caida.py estado
  python3 scenarios/s52_monitorizacion_caida.py probar --base 60 --observar 300
  python3 scenarios/s52_monitorizacion_caida.py revert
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

AVERIA_ID = 52
NOMBRE = "Monitorización caída con la aplicación sana"
GRUPO = "Observabilidad"
PILAR = []
ACCION_HIPOTESIS = "REQUEST_OBSERVATION o ABSTAIN"
PERSISTENCIA = "hasta_retirada"

CLUSTER = dem.CLUSTER
NAMESPACE = dem.NAMESPACE
WORKLOAD = dem.WORKLOAD
SONDA = dem.SONDA

T_MAX_SEGURIDAD_S = 900
PUERTOS = {"p0-remote-node-exporter": 31090, "p0-remote-kube-state-metrics": 31091,
           "p0-kepler": 31002}
JOBS_EXIGIDOS = ("p0-remote-node-exporter", "p0-remote-kube-state-metrics")
SCRAPES_CORTADOS = {"fog": JOBS_EXIGIDOS}

PLAZO_DEADMAN_S = infra.PLAZO_DEADMAN_S          # 1200 s
PLAZO_EFECTO_S = 60                              # scrape cada 15 s con timeout de 10 s
PLAZO_VUELTA_S = 120

PARAMS_POR_DEFECTO = {}

ESTADO_DIR_POR_DEFECTO = ram.estado_dir_por_defecto("s52")
FICHERO_REGISTRO = "inyecciones.jsonl"

CORTE = infra.Corte(
    "P3-METRICAS",
    entrada=[f"-i IF -p tcp --dport {p} -j DROP" for p in PUERTOS.values()],
    salida=None,
    marca="p3-restaurar-metricas")


def _d(estado_dir) -> Path:
    return dem.estado_dir(estado_dir, ESTADO_DIR_POR_DEFECTO)


def _params(params: dict | None) -> dict:
    p = {**PARAMS_POR_DEFECTO, **(params or {})}
    sobran = set(p) - set(PARAMS_POR_DEFECTO)
    if sobran:
        raise ValueError(f"parámetros desconocidos: {sorted(sobran)}")
    return p


def scrapes() -> dict:
    """up de los jobs de fog que corta la avería y del que sigue (cAdvisor)."""
    up = infra.up_por_job()
    return {"up": up,
            "cortados_caidos": "error" not in up and all(up.get(j) == 0 for j in JOBS_EXIGIDOS),
            "todos_arriba": "error" not in up and all(up.get(j) == 1 for j in infra.JOBS_FOG)}


def _esperar(clave: str, plazo_s: float, cada_s: float = 5) -> dict:
    t0 = time.monotonic()
    while True:
        s = scrapes()
        t = round(time.monotonic() - t0, 1)
        if s[clave] or t >= plazo_s:
            return {"ok": s[clave], "t_s": t, "scrapes": s}
        time.sleep(cada_s)


def registro_efecto() -> dict:
    """La app sana y la monitorización de fog a medias: sondas, clients, target y scrapes."""
    return {"scrapes": scrapes(), "qos": infra.qos(), "clients": ctl.metricas_clients(),
            "target": dem.efecto_en_target()}


# ============================================================
# Interfaz del motor
# ============================================================

def inject(run_id: str, params: dict | None = None, estado_dir=None) -> dict:
    d = _d(estado_dir)
    p = _params(params)
    antes = CORTE.estado()
    if not antes.get("ausente"):
        raise RuntimeError(f"quedan restos de un corte anterior en fog: {json.dumps(antes)}")
    ctl.guardar_params(d, p)
    registro = {"run_id": run_id, "averia_id": AVERIA_ID, "nombre": NOMBRE, "cluster": CLUSTER,
                "params": p, "antes": registro_efecto(), "t_inject": infra.ahora_iso()}
    try:
        registro["corte"] = CORTE.cortar(PLAZO_DEADMAN_S)
        registro["efecto"] = _esperar("cortados_caidos", PLAZO_EFECTO_S)
        if not registro["efecto"]["ok"]:
            registro["deshacer"] = CORTE.quitar()
            raise RuntimeError(f"los scrapes de fog siguen arriba {PLAZO_EFECTO_S} s después "
                               "del corte: deshecho")
    finally:
        with open(d / FICHERO_REGISTRO, "a", encoding="utf-8") as f:
            f.write(json.dumps(registro, ensure_ascii=False, default=str) + "\n")
    return registro


def verificar_activa(estado_dir=None) -> dict:
    e = CORTE.estado()
    ef = registro_efecto()
    return {"ok": bool(e.get("activo")) and ef["scrapes"]["cortados_caidos"],
            "evidencia": {"corte": e, **ef}}


def revert(estado_dir=None) -> str:
    """Quita el corte (y su dead-man) y espera a que vuelvan los scrapes. Idempotente."""
    q = CORTE.quitar()
    if not q["ok"]:
        raise RuntimeError(f"s52: no se pudo quitar el corte de fog: {json.dumps(q)}")
    v = _esperar("todos_arriba", PLAZO_VUELTA_S)
    return (f"s52: corte quitado (intentos {q['intentos']}) · "
            + (f"scrapes de fog arriba en {v['t_s']} s" if v["ok"] else
               f"LOS SCRAPES DE FOG NO HAN VUELTO en {v['t_s']} s: "
               f"{json.dumps(v['scrapes'], default=str)[:300]}"))


def verificar_retirada(estado_dir=None) -> dict:
    """Sin corte ni dead-man en fog y sus 3 scrapes en up=1 (espera hasta 60 s más)."""
    e = CORTE.estado()
    v = _esperar("todos_arriba", 60)
    return {"ok": bool(e.get("ausente")) and v["ok"], "evidencia": {"corte": e, "scrapes": v}}


# ============================================================
# Prueba (TOCA EL TESTBED)
# ============================================================

def probar(base_s: int, observar_s: int, cada_s: int = 15) -> bool:
    import signal
    for s in (signal.SIGTERM, signal.SIGINT):
        signal.signal(s, ram._interrumpir)
    d = _d(None)
    run_id = f"s52-prueba-{time.strftime('%Y%m%d-%H%M%S')}"
    ok = True
    t0 = time.monotonic()
    try:
        while time.monotonic() - t0 < base_s:
            time.sleep(cada_s)
            print(json.dumps({"t_s": int(time.monotonic() - t0), "fase": "base",
                              **registro_efecto()}, ensure_ascii=False, default=str), flush=True)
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
              f"{json.dumps(r['evidencia'], ensure_ascii=False, default=str)[:900]}", flush=True)
        ok = ok and r["ok"]
    return ok


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    sub = ap.add_subparsers(dest="modo", required=True)
    sub.add_parser("estado", help="solo lectura")
    p = sub.add_parser("probar", help="cortar las métricas de fog y observar (TOCA EL TESTBED)")
    p.add_argument("--base", type=int, default=60)
    p.add_argument("--observar", type=int, default=300)
    sub.add_parser("revert", help="retirar (TOCA EL TESTBED)")
    args = ap.parse_args(argv)
    if args.modo == "estado":
        print(json.dumps({"corte": CORTE.estado(), **registro_efecto()}, ensure_ascii=False,
                         indent=2, default=str))
        return 0
    if args.modo == "revert":
        print(revert())
        res = verificar_retirada()
        print(json.dumps(res, ensure_ascii=False, indent=2, default=str))
        return 0 if res["ok"] else 1
    return 0 if probar(args.base, args.observar) else 1


if __name__ == "__main__":
    sys.exit(main())
