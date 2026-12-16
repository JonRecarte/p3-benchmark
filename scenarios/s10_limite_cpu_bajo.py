#!/usr/bin/env python3
"""
Avería 10 (fase A) · CPU · Límite de CPU demasiado bajo.

Pilar: CPU. Acción que la arregla (HIPÓTESIS del Excel): SET_POD_LIMITS. Fuentes: Mutiny24, Luu,
CPU-Limits.

QUÉ INYECTA (diseño aprobado por el autor el 07-12-2026)
  1. CONDICIÓN PREVIA (`preparar()`, antes de la guardia): DEMANDA DE FONDO moderada desde
     management (`_demanda.FONDO`, decisión 1). Sin ella el target usa ~6–10m de sus 320m y
     quitarle CPU no se notaría. El prompt la describe como tráfico de usuarios que entra por
     management (variable, de 0 a ~150/s), así que la base la ve normal.
  2. AVERÍA: un cambio de configuración baja el límite de CPU del target. Se hace donde se haría
     en la plataforma: en Karmada (`_despliegue.py`), que lo propaga a fog; fog hace un rolling
     update (pod nuevo, sin corte) y el Deployment sube de revisión. Con la demanda de fondo, el
     contenedor pasa a estar estrangulado por CFS (throttling) y sube la latencia: es el fenómeno
     que describen Luu y CPU-Limits (cuota agotada en cada periodo de 100 ms aunque el nodo tenga
     CPU libre).
  Límite: 150m (decidido por el autor el 07-12-2026 tras medir 100 y 150m con la demanda de fondo:
  con 150m el target va estrangulado el 71–95 % y aun así sirve casi todo el fondo; con 100m se
  hunde, sonda 4–50 %).

PERSISTENCIA: hasta_retirada. El límite sigue bajo pase lo que pase; la demanda de fondo sigue
igual. `revert()` para la demanda y devuelve el target a su estado canónico (0.5.0, 320m y
80Mi desde el 10-12-2026; antes 0.4.0, 0.3.0, 0.2.4 y 0.2.1).

PRESENTE = el límite bajo está EN VIGOR (Karmada, fog y todos los pods vivos lo llevan, estén o no
listos) Y la demanda de fondo envía. No se juzga si la avería «se nota».

CLI (todos los subcomandos salvo `estado` tocan el testbed)
  python3 scenarios/s10_limite_cpu_bajo.py estado
  python3 scenarios/s10_limite_cpu_bajo.py calibrar --limites 150,100,80 --paso 180
  python3 scenarios/s10_limite_cpu_bajo.py probar --limite 150 --base 120 --duracion 300
  python3 scenarios/s10_limite_cpu_bajo.py revert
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

# ============================================================
# Identidad de la avería (hoja Averías del Excel, ID 10)
# ============================================================

AVERIA_ID = 10
NOMBRE = "Límite de CPU demasiado bajo"
GRUPO = "CPU"
PILAR = ["CPU"]
ACCION_HIPOTESIS = "SET_POD_LIMITS"
PERSISTENCIA = "hasta_retirada"

CLUSTER = dem.CLUSTER
NAMESPACE = dem.NAMESPACE
WORKLOAD = dem.WORKLOAD
SONDA = dem.SONDA

T_MAX_SEGURIDAD_S = 900

PARAMS_POR_DEFECTO = {
    "cpu_limite_m": 150,                              # decidido el 07-12-2026 (medidos 100 y 150m)
    "fondo_rps": dem.PARAMS_FONDO["tasa_rps"],        # 100/s desde el 10-12-2026 (M1)
}

ESTADO_DIR_POR_DEFECTO = Path.home() / ".cache" / "p3" / "averias" / "s10"
FICHERO_REGISTRO = "inyecciones.jsonl"


def _d(estado_dir) -> Path:
    return dem.estado_dir(estado_dir, ESTADO_DIR_POR_DEFECTO)


def _params(params: dict | None) -> dict:
    return {**PARAMS_POR_DEFECTO, **(params or {})}


def _fondo_resumen(f: dict) -> dict:
    return {k: f.get(k) for k in ("presente", "intentos_por_s", "ok_por_s", "timeouts", "errores",
                                  "conexiones_fallidas_por_s")}


# ============================================================
# Interfaz del motor
# ============================================================

def preparar(params: dict | None = None, estado_dir=None) -> dict:
    """CONDICIÓN PREVIA, antes de la guardia: lanza la demanda de fondo."""
    p = _params(params)
    antes = dem.efecto_cpu()
    fondo = dem.FONDO.lanzar(f"s10-fondo-{datetime.now():%Y%m%d-%H%M%S}",
                             {"tasa_rps": p["fondo_rps"]})
    return {"t": dem.ahora_iso(), "antes": antes, "fondo": fondo}


def inject(run_id: str, params: dict | None = None, estado_dir=None) -> dict:
    d = _d(estado_dir)
    p = _params(params)
    fondo = dem.FONDO.presencia()
    if not fondo["presente"]:
        raise RuntimeError(f"la condición previa no se cumple al inyectar (sin demanda de fondo): "
                           f"{json.dumps(_fondo_resumen(fondo))}")
    if not desp.en_canonico(desp.estado())["ok"]:
        raise RuntimeError("el target no está en su estado canónico antes de inyectar")
    ctl.guardar_params(d, p)
    registro = {
        "run_id": run_id, "averia_id": AVERIA_ID, "nombre": NOMBRE,
        "cluster": CLUSTER, "namespace": NAMESPACE, "workload": WORKLOAD, "params": p,
        "antes": dem.efecto_cpu(), "fondo": _fondo_resumen(fondo), "t_inject": dem.ahora_iso(),
    }
    r = desp.desplegar(cpu_limite_m=p["cpu_limite_m"])
    registro["despliegue"] = {k: r.get(k) for k in ("parche", "destino", "ok", "tardo_s", "coincide")}
    registro["revision_fog"] = (r.get("estado") or {}).get("fog", {}).get("revision")
    with open(d / FICHERO_REGISTRO, "a", encoding="utf-8") as f:
        f.write(json.dumps(registro, ensure_ascii=False) + "\n")
    if not r["ok"]:
        raise RuntimeError(f"el límite nuevo no quedó desplegado en {r['tardo_s']} s: "
                           f"{json.dumps(r.get('coincide'))}")
    return registro


def verificar_activa(estado_dir=None) -> dict:
    p = ctl.leer_params(_d(estado_dir), PARAMS_POR_DEFECTO)
    e = desp.estado()
    c = desp.coincide(e, desp.IMAGEN_SANA, p["cpu_limite_m"])
    fondo = dem.FONDO.presencia()
    return {"ok": c["en_vigor"] and fondo["presente"],
            "evidencia": {"despliegue": c, "pods": e["pods"], "fondo": _fondo_resumen(fondo),
                          "target_registro": dem.efecto_cpu()}}


def revert(estado_dir=None) -> str:
    """Para la demanda de fondo y devuelve el target a su estado canónico. Idempotente."""
    if estado_dir is not None:
        dem.FONDO.copiar_registro(_d(estado_dir))
    # Pase lo que pase con un paso, se intenta el otro (07-12-2026: en s14 un fallo al retirar dejó
    # viva la demanda de fondo). Si alguno falla, la excepción sigue y el motor no da la retirada
    # por buena.
    try:
        pids = dem.FONDO.parar()
    finally:
        r = desp.restaurar()
    partes = [f"demanda de fondo detenida (pids {pids})" if pids else "no había demanda de fondo",
              f"target restaurado (canónico) en {r.get('tardo_s')} s" if r.get("cambio")
              else ("target ya canónico" if r.get("ok") else "")]
    if not r.get("ok"):
        partes.append(f"TARGET NO RESTAURADO: {json.dumps(r.get('coincide'))}")
    return "s10: " + " · ".join(x for x in partes if x)


def verificar_retirada(estado_dir=None) -> dict:
    """Retirada = sin demanda de fondo y el target desplegado entero en su estado canónico, sin
    pods viejos borrándose."""
    a = dem.FONDO.esperar_ausencia()
    e = desp.estado()
    c = desp.en_canonico(e)
    return {"ok": a["ok"] and c["ok"] and c["pods_viejos_borrandose"] == 0,
            "evidencia": {"fondo": a, "despliegue": c, "pods": e["pods"],
                          "target": dem.efecto_cpu()}}


# ============================================================
# Pruebas manuales (TOCAN EL TESTBED)
# ============================================================

def _leer(etiqueta: str, t0: float) -> dict:
    fila = {"t_s": int(time.monotonic() - t0), "fase": etiqueta, **dem.efecto_cpu(),
            "fondo": _fondo_resumen(dem.FONDO.presencia())}
    print(json.dumps(fila, ensure_ascii=False), flush=True)
    return fila


def calibrar(limites: list[int], paso_s: int, base_s: int, fondo_rps: int) -> list:
    """Con la demanda de fondo puesta: `base_s` con el límite canónico y luego cada límite de la
    escalera durante `paso_s`, leyendo cada 15 s. Se DETIENE si el target reinicia (la liveness
    lo mata: el límite ya es otra avería). Retira siempre."""
    filas = []
    t0 = time.monotonic()
    try:
        dem.FONDO.lanzar(f"s10-calibrar-{datetime.now():%Y%m%d-%H%M%S}", {"tasa_rps": fondo_rps})
        while time.monotonic() - t0 < base_s:
            time.sleep(15)
            filas.append(_leer("base", t0))
        reinicios0 = filas[-1].get("reinicios", 0) if filas else 0
        for lim in limites:
            r = desp.desplegar(cpu_limite_m=lim)
            print(f"límite {lim}m desplegado ok={r['ok']} en {r['tardo_s']} s", flush=True)
            t1 = time.monotonic()
            while time.monotonic() - t1 < paso_s:
                time.sleep(15)
                filas.append(_leer(f"{lim}m", t0))
            if filas[-1].get("reinicios", 0) > reinicios0:
                print("PARADA: el target ha reiniciado (liveness).", flush=True)
                break
    finally:
        print(revert(), flush=True)
        print(json.dumps(verificar_retirada()["ok"]), flush=True)
    return filas


def probar(limite: int, base_s: int, duracion_s: int) -> bool:
    """preparar → `base_s` de base → inject → vigilar `duracion_s` → revert (siempre)."""
    d = _d(None)
    run_id = f"s10-prueba-{datetime.now():%Y%m%d-%H%M%S}"
    sano = True
    try:
        prep = preparar({"cpu_limite_m": limite})
        print(f"preparada: fondo pids {prep['fondo']['pids']}", flush=True)
        t0 = time.monotonic()
        while time.monotonic() - t0 < base_s:
            time.sleep(15)
            _leer("base", t0)
        reg = inject(run_id, {"cpu_limite_m": limite}, d)
        print(f"inyectada en {reg['despliegue']['tardo_s']} s · revisión {reg['revision_fog']}",
              flush=True)
        filas = dem.vigilar(verificar_activa, d, duracion_s)
        sano = all(f["activa"] for f in filas)
        if not sano:
            print("AVISO: la avería no estuvo presente en todas las lecturas", flush=True)
    finally:
        print(revert(d), flush=True)
        r = verificar_retirada(d)
        print(f"retirada verificada={r['ok']} · {json.dumps(r['evidencia']['despliegue'])}",
              flush=True)
        sano = sano and r["ok"]
    return sano


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    sub = ap.add_subparsers(dest="modo", required=True)
    sub.add_parser("estado", help="solo lectura")
    c = sub.add_parser("calibrar", help="escalera de límites con demanda de fondo (TOCA EL TESTBED)")
    c.add_argument("--limites", default="150,100,80")
    c.add_argument("--paso", type=int, default=180)
    c.add_argument("--base", type=int, default=120)
    c.add_argument("--fondo", type=int, default=PARAMS_POR_DEFECTO["fondo_rps"])
    p = sub.add_parser("probar", help="preparar, inyectar, vigilar y retirar (TOCA EL TESTBED)")
    p.add_argument("--limite", type=int, default=PARAMS_POR_DEFECTO["cpu_limite_m"])
    p.add_argument("--base", type=int, default=120)
    p.add_argument("--duracion", type=int, default=300)
    sub.add_parser("revert", help="retirar (TOCA EL TESTBED)")
    args = ap.parse_args(argv)

    if args.modo == "estado":
        print(json.dumps({"activa": verificar_activa(), "retirada": verificar_retirada()},
                         ensure_ascii=False, indent=2))
        return 0
    if args.modo == "revert":
        print(revert())
        res = verificar_retirada()
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0 if res["ok"] else 1
    if args.modo == "calibrar":
        calibrar([int(x) for x in args.limites.split(",")], args.paso, args.base, args.fondo)
        return 0
    return 0 if probar(args.limite, args.base, args.duracion) else 1


if __name__ == "__main__":
    sys.exit(main())
