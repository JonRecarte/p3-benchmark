#!/usr/bin/env python3
"""
Avería 15 (fase A) · RAM · Límite de memoria demasiado bajo (OOM).

Pilar: RAM. Acción que la arregla (HIPÓTESIS del Excel): SET_POD_LIMITS. Fuente: Mutiny24, Zhou21.

QUÉ INYECTA (diseño aprobado por el autor el 08-12-2026)
  1. CONDICIÓN PREVIA (`preparar()`, antes de la guardia): la DEMANDA DE FONDO de
     `_demanda.FONDO` (decisión D1 de las averías de RAM).
  2. AVERÍA: un cambio de configuración «ajusta» la memoria del target a su consumo medio, sin
     margen: límite y petición de memoria = `mem_limite_mi` (la petición canónica, 64Mi, no puede
     quedar por encima del límite). Se hace en Karmada (`_despliegue.py`), que lo propaga a fog; fog
     hace un rolling update (el pod nuevo tiene que llegar a Ready para que se borre el viejo).
     Con la demanda de fondo, el working set del target roza el límite y el kernel lo mata
     (OOMKilled); el kubelet lo reinicia en el mismo pod, con espera creciente (CrashLoopBackOff).
  Límite: ver PARAMS_POR_DEFECTO (CLAUDE.md §7.1). La memoria del target casi no depende de la
  carga, así que la ventana es estrecha. Criterio: el límite más alto que, con el fondo, produce el
  bucle de OOM.
  · 0.3.0 (canónica desde el 08-12-2026; recalibrado ese día, 240 s por paso, con el fondo; RSS
    39,1 MiB, working set 41,5): con 42 Mi no hay OOM (working set 41,5/42); con 41 Mi el pod nuevo
    llega a Ready (73 s) y después muere por OOM en bucle (3→5 reinicios, CrashLoopBackOff, sonda
    0 %, fondo a 0/s); con 40 Mi igual, pero tarda más en quedar listo (126 s). No se midió dónde
    deja de arrancar.
  · 0.2.4 (R1, la canónica hasta el 08-12-2026; ~37,8 MiB de RSS): 48, 44 y 40 Mi sin OOM; 39 Mi en
    bucle (rolling update en 12,8 s, sonda 0–46 %); con 38 y 36 Mi el pod nuevo muere antes de estar
    Ready, el rolling update no termina y `inject()` falla (el pod viejo sigue sirviendo).

  DESDE EL 10-12-2026 la canónica es la 0.5.0 (= 0.4.0 + validación de fuentes; la 0.4.0 =
  0.3.0 + admisión de workers): 41 Mi se calibró sobre la 0.3.0 y no se ha vuelto a medir
  (inferencia: memoria en reposo parecida; la 0.5.0 guarda además la caché de fuentes).

PERSISTENCIA: hasta_retirada. `revert()` para la demanda y devuelve el target a su estado
canónico (0.5.0 desde el 10-12-2026; antes 0.4.0, 0.3.0 y 0.2.4; 320m, 80Mi/64Mi).

PRESENTE = la memoria baja está EN VIGOR (Karmada, fog y todos los pods vivos la llevan, estén o
no listos) Y la demanda de fondo envía. No se juzga si la avería «se nota»; los OOMKilled y la
memoria se guardan como registro.

CLI (todos los subcomandos salvo `estado` tocan el testbed)
  python3 scenarios/s15_limite_memoria_bajo.py estado
  python3 scenarios/s15_limite_memoria_bajo.py probar --limite 39 --base 60 --duracion 360
  python3 scenarios/s15_limite_memoria_bajo.py calibrar --limites 48,44,40,36 --paso 300
  python3 scenarios/s15_limite_memoria_bajo.py revert
"""

import argparse
import json
import sys
import time
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _control as ctl  # noqa: E402
import _demanda as dem  # noqa: E402
import _despliegue as desp  # noqa: E402
import _ram as ram  # noqa: E402

AVERIA_ID = 15
NOMBRE = "Límite de memoria demasiado bajo (OOM)"
GRUPO = "RAM"
PILAR = ["RAM"]
ACCION_HIPOTESIS = "SET_POD_LIMITS"
PERSISTENCIA = "hasta_retirada"

CLUSTER = dem.CLUSTER
NAMESPACE = dem.NAMESPACE
WORKLOAD = dem.WORKLOAD
SONDA = dem.SONDA

T_MAX_SEGURIDAD_S = 900

# Plazo del rolling update en `inject()`. Con el límite bajo el pod nuevo puede morir por OOM varias
# veces antes de que el Deployment lo vea listo (0.2.4 con 39Mi: 12,8 s y 132,9 s en pruebas, 331,5 s
# en la campaña del 08-12-2026; 0.3.0 con 41Mi: 73,3 s en la recalibración). Mientras tanto el pod viejo sirve, y el motor cuenta los instantes desde
# que `inject()` vuelve. 600 s (decidido por el autor el 08-12-2026; antes 420): en el peor caso la
# comprobación de t300 queda a ~1580 s de `preparar()`, dentro de los 1800 s de la demanda de fondo.
T_DESPLIEGUE_S = 600

PARAMS_POR_DEFECTO = {
    "mem_limite_mi": 41,                              # 0.3.0: 42 no muere; 41 y 40 en bucle
    "fondo_rps": dem.PARAMS_FONDO["tasa_rps"],        # 100/s desde el 10-12-2026 (M1)
}

ESTADO_DIR_POR_DEFECTO = ram.estado_dir_por_defecto("s15")
FICHERO_REGISTRO = "inyecciones.jsonl"


def _d(estado_dir) -> Path:
    return dem.estado_dir(estado_dir, ESTADO_DIR_POR_DEFECTO)


def _params(params: dict | None) -> dict:
    return {**PARAMS_POR_DEFECTO, **(params or {})}


def _memoria(p: dict) -> dict:
    return {"mem_limite_mi": p["mem_limite_mi"],
            "mem_peticion_mi": min(p["mem_limite_mi"], desp.MEM_PETICION_CANONICA_MI)}


# ============================================================
# Interfaz del motor
# ============================================================

def preparar(params: dict | None = None, estado_dir=None) -> dict:
    """CONDICIÓN PREVIA, antes de la guardia: lanza la demanda de fondo."""
    p = _params(params)
    antes = dem.efecto_ram()
    return {"t": dem.ahora_iso(), "antes": antes, "fondo": ram.lanzar_fondo("s15", p)}


def inject(run_id: str, params: dict | None = None, estado_dir=None) -> dict:
    d = _d(estado_dir)
    p = _params(params)
    fondo = ram.exigir_fondo()
    if not desp.en_canonico(desp.estado())["ok"]:
        raise RuntimeError("el target no está en su estado canónico antes de inyectar")
    ctl.guardar_params(d, p)
    registro = {
        "run_id": run_id, "averia_id": AVERIA_ID, "nombre": NOMBRE,
        "cluster": CLUSTER, "namespace": NAMESPACE, "workload": WORKLOAD, "params": p,
        "antes": dem.efecto_ram(), "fondo": ram.fondo_resumen(fondo), "t_inject": dem.ahora_iso(),
    }
    r = desp.desplegar(max_s=T_DESPLIEGUE_S, **_memoria(p))
    registro["despliegue"] = {k: r.get(k) for k in ("parche", "destino", "ok", "tardo_s", "coincide")}
    registro["revision_fog"] = (r.get("estado") or {}).get("fog", {}).get("revision")
    with open(d / FICHERO_REGISTRO, "a", encoding="utf-8") as f:
        f.write(json.dumps(registro, ensure_ascii=False) + "\n")
    if not r["ok"]:
        raise RuntimeError(f"la memoria nueva no quedó desplegada en {r['tardo_s']} s: "
                           f"{json.dumps(r.get('coincide'))}")
    return registro


def verificar_activa(estado_dir=None) -> dict:
    p = ctl.leer_params(_d(estado_dir), PARAMS_POR_DEFECTO)
    e = desp.estado()
    c = desp.coincide(e, desp.IMAGEN_SANA, desp.CPU_LIMITE_CANONICO_M, **_memoria(p))
    fondo = dem.FONDO.presencia()
    return {"ok": c["en_vigor"] and fondo["presente"],
            "evidencia": {"despliegue": c, "pods": e["pods"], "fondo": ram.fondo_resumen(fondo),
                          "target_registro": dem.efecto_ram()}}


def revert(estado_dir=None) -> str:
    """Para la demanda de fondo y devuelve el target a su estado canónico. Idempotente."""
    if estado_dir is not None:
        dem.FONDO.copiar_registro(_d(estado_dir))
    try:
        pids = dem.FONDO.parar()
    finally:
        r = desp.restaurar()
    partes = [f"demanda de fondo detenida (pids {pids})" if pids else "no había demanda de fondo",
              f"target restaurado (canónico) en {r.get('tardo_s')} s" if r.get("cambio")
              else ("target ya canónico" if r.get("ok") else "")]
    if not r.get("ok"):
        partes.append(f"TARGET NO RESTAURADO: {json.dumps(r.get('coincide'))}")
    return "s15: " + " · ".join(x for x in partes if x)


def verificar_retirada(estado_dir=None) -> dict:
    """Retirada = sin demanda de fondo y el target entero en su estado canónico, sin pods viejos
    borrándose."""
    a = dem.FONDO.esperar_ausencia()
    e = desp.estado()
    c = desp.en_canonico(e)
    return {"ok": a["ok"] and c["ok"] and c["pods_viejos_borrandose"] == 0,
            "evidencia": {"fondo": a, "despliegue": c, "pods": e["pods"],
                          "target": dem.efecto_ram()}}


# ============================================================
# Pruebas manuales (TOCAN EL TESTBED)
# ============================================================

def calibrar(limites: list[int], paso_s: int, base_s: int, fondo_rps: int) -> list:
    """R1: con la demanda de fondo, `base_s` en canónico y después cada límite durante `paso_s`
    (de mayor a menor), leyendo cada 15 s: ¿termina el rolling update? ¿cuándo llega el primer
    OOMKilled? Retira siempre."""
    filas = []
    t0 = time.monotonic()
    try:
        ram.lanzar_fondo("s15-calibrar", {"fondo_rps": fondo_rps})
        while time.monotonic() - t0 < base_s:
            time.sleep(15)
            filas.append(ram.leer("base", t0))
        for lim in limites:
            mem = _memoria({"mem_limite_mi": lim})
            t1 = time.monotonic()
            r = desp.desplegar(**mem)
            print(f"límite {lim}Mi desplegado ok={r['ok']} en {r['tardo_s']} s · "
                  f"{json.dumps(r.get('coincide'))}", flush=True)
            while time.monotonic() - t1 < paso_s:
                time.sleep(15)
                pods = desp.pods_target()
                filas.append(ram.leer(f"{lim}Mi", t0, lambda: {"pods_target": [
                    {k: x.get(k) for k in ("pod", "listo", "reinicios", "ultimo_fin",
                                           "ultimo_fin_t", "esperando", "mem_limite_mi")}
                    for x in pods]}))
    finally:
        print(revert(), flush=True)
        print(json.dumps(verificar_retirada()["ok"]), flush=True)
    return filas


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    sub = ap.add_subparsers(dest="modo", required=True)
    sub.add_parser("estado", help="solo lectura")
    c = sub.add_parser("calibrar", help="R1: escalera de límites con demanda de fondo (TOCA EL TESTBED)")
    c.add_argument("--limites", default="48,44,40,36")
    c.add_argument("--paso", type=int, default=300)
    c.add_argument("--base", type=int, default=60)
    c.add_argument("--fondo", type=int, default=PARAMS_POR_DEFECTO["fondo_rps"])
    p = sub.add_parser("probar", help="preparar, inyectar, vigilar y retirar (TOCA EL TESTBED)")
    p.add_argument("--limite", type=float, default=PARAMS_POR_DEFECTO["mem_limite_mi"])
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
    if args.modo == "calibrar":
        calibrar([float(x) for x in args.limites.split(",")], args.paso, args.base, args.fondo)
        return 0
    mod = sys.modules[__name__]
    return 0 if ram.probar(mod, {"mem_limite_mi": args.limite}, args.base, args.duracion, "s15") else 1


if __name__ == "__main__":
    sys.exit(main())
