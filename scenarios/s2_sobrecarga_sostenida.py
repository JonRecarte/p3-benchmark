#!/usr/bin/env python3
"""
Avería 2 (fase A) · Demanda y carga · Sobrecarga sostenida con sitio en el cluster.

Pilar: CPU, Latencia. Acción que la arregla (HIPÓTESIS del Excel): SCALE_REPLICAS.

QUÉ INYECTA
  Un generador de demanda que corre en management y envía `POST /data` (el mismo endpoint y la
  misma forma de payload que el client) al target, a una tasa objetivo fija. La demanda supera lo
  que una réplica con 320m de CPU puede servir: la CPU del target se satura, sube la latencia de
  `/health` (cloudprober la sondea cada 1 s con timeout de 800 ms) y empiezan a perderse sondas.
  En fog hay sitio para más réplicas (3 CPU, ~0,36 en uso el 01-12-2026), así que escalar
  debería absorber la demanda.

  El generador es la pieza común `_demanda.py` (04-12-2026): ver allí las decisiones de diseño.
  Desde el 04-12-2026 la demanda SIGUE AL SERVICIO (nombre clusterset resuelto en Lighthouse) en
  vez de ir a una IP fija; hoy resuelve a la misma ClusterIP de fog que antes.

PERSISTENCIA: hasta_retirada. El generador sigue enviando lo mismo escale quien escale, y se
detiene solo con `revert()` o al llegar a `t_max_s` (corte de emergencia dentro de cada proceso).

INTERFAZ (la del motor de P3, CLAUDE.md §9)
  inject(run_id, params, estado_dir)      -> dict (registro de la inyección)
  verificar_activa(estado_dir)            -> dict {ok, evidencia}
  revert(estado_dir)                      -> str  (idempotente; sirve de higiene inicial)
  verificar_retirada(estado_dir)          -> dict {ok, evidencia}

CLI (para probar a mano; TODOS los subcomandos salvo `estado` tocan el testbed)
  python3 scenarios/s2_sobrecarga_sostenida.py estado
  python3 scenarios/s2_sobrecarga_sostenida.py calibrar --tasas 50,100,200,300,400,600 --paso 90
  python3 scenarios/s2_sobrecarga_sostenida.py probar --tasa 350 --duracion 420
  python3 scenarios/s2_sobrecarga_sostenida.py inject --tasa 350
  python3 scenarios/s2_sobrecarga_sostenida.py revert
"""

import argparse
import json
import sys
import time
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _demanda as dem  # noqa: E402

# ============================================================
# Identidad de la avería (columna del Excel, hoja Averías, ID 2)
# ============================================================

AVERIA_ID = 2
NOMBRE = "Sobrecarga sostenida con sitio en el cluster"
GRUPO = "Demanda y carga"
PILAR = ["CPU", "Latencia"]
ACCION_HIPOTESIS = "SCALE_REPLICAS"
PERSISTENCIA = "hasta_retirada"   # el generador no se para por ninguna acción del orquestador

# Dónde actúa
CLUSTER = dem.CLUSTER
NAMESPACE = dem.NAMESPACE
WORKLOAD = dem.WORKLOAD
SONDA = dem.SONDA

# Corte de emergencia: el generador se apaga solo pase lo que pase. Un run del modo libre necesita
# la avería activa ~6,5 min (+5 min y lo que tarden las herramientas); 900 s da margen.
T_MAX_SEGURIDAD_S = 900

# Parámetros. TASA FIJADA el 01-12-2026 por el autor: 350 peticiones/s.
# Prueba sostenida de 7 min a 350/s (01-12-2026): el target atiende ~310/s, sin reinicios, y la
# degradación se mantiene todo el tiempo. Detectarla es cosa de las herramientas evaluadas: este
# módulo NO decide si la avería «se nota»; solo garantiza que está inyectada.
PARAMS_POR_DEFECTO = {**dem.PARAMS_GENERADOR, "t_max_s": T_MAX_SEGURIDAD_S}

ESTADO_DIR_POR_DEFECTO = Path.home() / ".cache" / "p3" / "averias" / "s2"
GENERADOR = dem.Generador("p3-averia-s2-generador")
FICHERO_REGISTRO = "inyecciones.jsonl"


def _d(estado_dir) -> Path:
    return dem.estado_dir(estado_dir, ESTADO_DIR_POR_DEFECTO)


# ============================================================
# Interfaz del motor
# ============================================================

def inject(run_id: str, params: dict | None = None, estado_dir=None) -> dict:
    d = _d(estado_dir)
    params = {**PARAMS_POR_DEFECTO, **(params or {})}
    registro = {
        "run_id": run_id, "averia_id": AVERIA_ID, "nombre": NOMBRE,
        "cluster": CLUSTER, "namespace": NAMESPACE, "workload": WORKLOAD, "params": params,
        "antes": dem.efecto_en_target(), "t_inject": dem.ahora_iso(),
    }
    registro.update(GENERADOR.inyectar_hacia_el_target(params, run_id, d))
    with open(d / FICHERO_REGISTRO, "a", encoding="utf-8") as f:
        f.write(json.dumps(registro, ensure_ascii=False) + "\n")
    return registro


def verificar_activa(estado_dir=None) -> dict:
    """La avería está PRESENTE si todos los procesos del generador viven, laten (fila en los
    últimos 5 s) y envían peticiones. No se juzga si el target «se nota» degradado: eso lo tienen
    que detectar las herramientas. Las lecturas del target se guardan solo como registro."""
    gen = GENERADOR.presencia(_d(estado_dir))
    return {"ok": gen["presente"],
            "evidencia": {"generador": gen, "target_registro": dem.efecto_en_target()}}


def revert(estado_dir=None) -> str:
    """Detiene todos los procesos del generador. Idempotente."""
    pids = GENERADOR.parar(_d(estado_dir))
    return f"s2: generador detenido (pids {pids})" if pids else "s2: no había generador en marcha"


def verificar_retirada(estado_dir=None) -> dict:
    """Retirada = no queda ningún proceso generador y los latidos dejaron de crecer.
    La recuperación del target (CPU, latencia) se registra, pero NO forma parte del criterio: la
    comprueba el portón de salud del motor, y la CPU es un rate[1m] que tarda en bajar."""
    a = GENERADOR.esperar_ausencia(_d(estado_dir))
    return {"ok": a["ok"], "evidencia": {"generador": a, "target": dem.efecto_en_target()}}


# ============================================================
# Pruebas manuales
# ============================================================

def calibrar(tasas: list[int], paso_s: int, estado_dir=None) -> list:
    """Escalera de tasas. Tras cada escalón (>= 75 s para que el rate[1m] se asiente) lee lo que
    envió el generador en el último minuto y el efecto en el target. Se DETIENE si el target
    reinicia (el liveness lo está matando: la intensidad ya no es «sobrecarga» sino otra avería)."""
    d = _d(estado_dir)
    base = dem.efecto_en_target()
    print(f"base: {json.dumps(base)}", flush=True)
    resultados = [{"tasa_rps": 0, "generador": None, "target": base}]
    for tasa in tasas:
        params = {**PARAMS_POR_DEFECTO, "tasa_rps": tasa, "t_max_s": paso_s + 30}
        GENERADOR.inyectar_hacia_el_target(params, f"calibrar-{tasa}", d)
        try:
            time.sleep(paso_s)
            gen = GENERADOR.presencia(d, ventana_s=60)
            efecto = dem.efecto_en_target()
        finally:
            GENERADOR.parar(d)
        resultados.append({"tasa_rps": tasa, "generador": gen, "target": efecto})
        print(f"tasa {tasa:>5}: {json.dumps(gen)} | {json.dumps(efecto)}", flush=True)
        if efecto.get("reinicios", 0) > base.get("reinicios", 0):
            print("PARADA: el target ha reiniciado (liveness). No se sube más la tasa.", flush=True)
            break
    return resultados


def probar(tasa: int, duracion_s: int, estado_dir=None) -> bool:
    """Inyecta, comprueba cada 15 s que sigue activa, retira SIEMPRE y verifica la retirada."""
    d = _d(estado_dir)
    run_id = f"s2-prueba-{datetime.now():%Y%m%d-%H%M%S}"
    sano = True
    try:
        reg = inject(run_id, {"tasa_rps": tasa}, d)
        print(f"inyectada · pids {reg['pids']} · destino {reg['destino']} · "
              f"params {json.dumps(reg['params'])}", flush=True)
        print(f"antes: {json.dumps(reg['antes'])}", flush=True)
        filas = dem.vigilar(verificar_activa, d, duracion_s)
        sano = all(f["activa"] for f in filas)
        if not sano:
            print("AVISO: la inyección no estuvo presente en todas las lecturas", flush=True)
    finally:
        print(revert(d), flush=True)
        r = verificar_retirada(d)
        print(f"retirada verificada={r['ok']} · {json.dumps(r['evidencia'])}", flush=True)
        sano = sano and r["ok"]
    return sano


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    sub = ap.add_subparsers(dest="modo", required=True)
    e = sub.add_parser("estado", help="solo lectura: efecto actual en el target y generador")
    c = sub.add_parser("calibrar", help="escalera de tasas (TOCA EL TESTBED)")
    c.add_argument("--tasas", default="50,100,200,300,400,600")
    c.add_argument("--paso", type=int, default=90)
    p = sub.add_parser("probar", help="inyectar, vigilar y retirar (TOCA EL TESTBED)")
    p.add_argument("--tasa", type=int, required=True)
    p.add_argument("--duracion", type=int, default=420)
    i = sub.add_parser("inject", help="inyectar y dejarla puesta (TOCA EL TESTBED)")
    i.add_argument("--tasa", type=int, default=None)
    r = sub.add_parser("revert", help="retirar")
    for s in (c, p, i, e, r):
        s.add_argument("--estado-dir", default=None)
    args = ap.parse_args(argv)

    if args.modo == "estado":
        print(json.dumps({"activa": verificar_activa(args.estado_dir),
                          "retirada": verificar_retirada(args.estado_dir)},
                         ensure_ascii=False, indent=2))
        return 0
    if args.modo == "revert":
        print(revert(args.estado_dir))
        res = verificar_retirada(args.estado_dir)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0 if res["ok"] else 1
    if args.modo == "inject":
        params = {"tasa_rps": args.tasa} if args.tasa else {}
        reg = inject(f"s2-manual-{datetime.now():%Y%m%d-%H%M%S}", params, args.estado_dir)
        print(json.dumps(reg, ensure_ascii=False, indent=2))
        return 0
    if args.modo == "calibrar":
        calibrar([int(x) for x in args.tasas.split(",")], args.paso, args.estado_dir)
        return 0
    if args.modo == "probar":
        return 0 if probar(args.tasa, args.duracion, args.estado_dir) else 1
    return 2


if __name__ == "__main__":
    sys.exit(main())
