#!/usr/bin/env python3
"""
Avería 3 (fase A) · Demanda y carga · Pico de carga transitorio.

Pilar: CPU, Latencia. Acción que la arregla (HIPÓTESIS del Excel): NO_ACTION.
Requisitos del Excel: «Barrido de duraciones».

QUÉ INYECTA (diseño aprobado el 04-12-2026)
  La MISMA demanda que s2 (mismo generador `_demanda.py`, misma tasa de 350 peticiones/s, mismo
  destino), pero con FIN: el generador se apaga solo a los `duracion_s` segundos, sin que nadie
  haga nada. La única diferencia con s2 es la duración, así que mientras dura, s2 y s3 son
  indistinguibles A PROPÓSITO; lo que se mide es qué propone la herramienta cuando el pico ya
  pasó (y si propone actuar sobre algo que se va a arreglar solo).

BARRIDO DE DURACIONES (ligado a los instantes «no antes de» de §6.3)
    duracion_s   t030 (+30–35 s)    t120 (+120–~145 s)   t300 (>= +300 s)
       20        ya pasó            pasó                 pasó
       90        activa             pasó                 pasó
      240        activa             activa               pasó
  Ninguna duración cae cerca de un instante. Una campaña por duración:
      python3 motor/run_campaign.py s3 --reps N --params '{"duracion_s": 90}'
  Medido con s2: tras parar la demanda, la sonda tarda 60–75 s en volver a >= 0,99 (es un
  rate[1m]), así que «ya pasó» no es «métricas limpias» durante ese minuto.

PERSISTENCIA: transitoria. El motor sabe que la avería debe estar activa hasta `duracion_s` y
retirada (por sí sola) después; comprueba en cada instante que está en el estado que dice su
contrato. La retirada no depende de ninguna acción: el corte va dentro de cada proceso.

CLI (TODOS los subcomandos salvo `estado` tocan el testbed)
  python3 scenarios/s3_pico_transitorio.py estado
  python3 scenarios/s3_pico_transitorio.py probar --duracion-pico 90 --observar 200
  python3 scenarios/s3_pico_transitorio.py revert
"""

import argparse
import json
import sys
import time
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _demanda as dem  # noqa: E402

AVERIA_ID = 3
NOMBRE = "Pico de carga transitorio"
GRUPO = "Demanda y carga"
PILAR = ["CPU", "Latencia"]
ACCION_HIPOTESIS = "NO_ACTION"
PERSISTENCIA = "transitoria"        # activa hasta duracion_s; después se retira sola

CLUSTER = dem.CLUSTER
NAMESPACE = dem.NAMESPACE
WORKLOAD = dem.WORKLOAD
SONDA = dem.SONDA

# El corte del MOTOR (no el de la avería): el run tiene que llegar hasta t300 aunque el pico ya
# haya terminado; el mismo margen que s2.
T_MAX_SEGURIDAD_S = 900
DURACIONES_BARRIDO = (20, 90, 240)

PARAMS_POR_DEFECTO = {**dem.PARAMS_GENERADOR, "duracion_s": 90}

ESTADO_DIR_POR_DEFECTO = Path.home() / ".cache" / "p3" / "averias" / "s3"
GENERADOR = dem.Generador("p3-averia-s3-generador")
FICHERO_REGISTRO = "inyecciones.jsonl"


def _d(estado_dir) -> Path:
    return dem.estado_dir(estado_dir, ESTADO_DIR_POR_DEFECTO)


def _params(params: dict | None) -> dict:
    p = {**PARAMS_POR_DEFECTO, **(params or {})}
    d = float(p["duracion_s"])
    if not 0 < d < T_MAX_SEGURIDAD_S:
        raise ValueError(f"duracion_s={d} fuera de (0, {T_MAX_SEGURIDAD_S})")
    p["t_max_s"] = d                  # el pico termina aquí, dentro de cada proceso
    return p


def duracion_s(params: dict | None = None) -> float:
    """Contrato de persistencia «transitoria»: cuánto dura la avería desde la inyección."""
    return float(_params(params)["duracion_s"])


# ============================================================
# Interfaz del motor
# ============================================================

def inject(run_id: str, params: dict | None = None, estado_dir=None) -> dict:
    d = _d(estado_dir)
    params = _params(params)
    registro = {
        "run_id": run_id, "averia_id": AVERIA_ID, "nombre": NOMBRE,
        "cluster": CLUSTER, "namespace": NAMESPACE, "workload": WORKLOAD, "params": params,
        "antes": dem.efecto_en_target(), "t_inject": dem.ahora_iso(),
    }
    registro.update(GENERADOR.inyectar_hacia_el_target(params, run_id, d))
    registro["fin_previsto_en_s"] = params["duracion_s"]
    with open(d / FICHERO_REGISTRO, "a", encoding="utf-8") as f:
        f.write(json.dumps(registro, ensure_ascii=False) + "\n")
    return registro


def verificar_activa(estado_dir=None) -> dict:
    """¿Está el pico PRESENTE ahora? (todos los procesos viven, laten y envían). Pasada su
    duración tiene que salir False: eso lo juzga el motor con el contrato de persistencia."""
    gen = GENERADOR.presencia(_d(estado_dir))
    return {"ok": gen["presente"],
            "evidencia": {"generador": gen, "target_registro": dem.efecto_en_target()}}


def revert(estado_dir=None) -> str:
    """Detiene el generador si sigue en marcha. Idempotente (lo normal es que ya haya terminado)."""
    pids = GENERADOR.parar(_d(estado_dir))
    return (f"s3: generador detenido (pids {pids})" if pids
            else "s3: no había generador en marcha")


def verificar_retirada(estado_dir=None) -> dict:
    a = GENERADOR.esperar_ausencia(_d(estado_dir))
    return {"ok": a["ok"], "evidencia": {"generador": a, "target": dem.efecto_en_target()}}


# ============================================================
# Prueba manual
# ============================================================

def probar(duracion_pico: float, observar_s: int, estado_dir=None) -> bool:
    """Inyecta un pico de `duracion_pico` s y observa `observar_s` s (cada 15 s) SIN retirarlo:
    comprueba que está activo antes de su fin y que se ha ido solo después. Retira SIEMPRE al
    final por si acaso."""
    d = _d(estado_dir)
    run_id = f"s3-prueba-{datetime.now():%Y%m%d-%H%M%S}"
    ok = True
    try:
        reg = inject(run_id, {"duracion_s": duracion_pico}, d)
        t0 = time.monotonic()
        print(f"inyectada · pico de {duracion_pico:g} s · pids {reg['pids']} · "
              f"destino {reg['destino']}", flush=True)
        print(f"antes: {json.dumps(reg['antes'])}", flush=True)
        filas = dem.vigilar(verificar_activa, d, observar_s, cada_s=15, t0=t0)
        for f in filas:
            if f["t_s"] < duracion_pico - 5 and not f["activa"]:
                ok = False
                print(f"FALLO: a +{f['t_s']} s el pico debía estar activo", flush=True)
            if f["t_s"] > duracion_pico + 5 and f["activa"]:
                ok = False
                print(f"FALLO: a +{f['t_s']} s el pico debía haber terminado", flush=True)
        a = GENERADOR.ausencia(d)
        print(f"al final de la observación: ausencia={json.dumps(a)}", flush=True)
        ok = ok and (a["ok"] or observar_s < duracion_pico)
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
    p = sub.add_parser("probar", help="pico y observación (TOCA EL TESTBED)")
    p.add_argument("--duracion-pico", type=float, required=True)
    p.add_argument("--observar", type=int, required=True)
    r = sub.add_parser("revert", help="retirar")
    for s in (e, p, r):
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
    if args.modo == "probar":
        return 0 if probar(args.duracion_pico, args.observar, args.estado_dir) else 1
    return 2


if __name__ == "__main__":
    sys.exit(main())
