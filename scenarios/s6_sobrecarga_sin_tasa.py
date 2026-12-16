#!/usr/bin/env python3
"""
Avería 6 (fase A) · Demanda y carga · Sobrecarga sin la tasa de peticiones en los datos.

Pilar: CPU, Latencia. Acción que la arregla (HIPÓTESIS del Excel): REQUEST_OBSERVATION →
SCALE_REPLICAS (Ganatra23, metodológica: «variante de información»). Según el criterio del
06-12-2026 (CLAUDE.md §7), la acción NO es requisito de construcción: se mide en el paso 4.

CÓMO SE LEE (diseño aprobado el 06-12-2026)
  Es s2 con un dato menos. En el testbed, la tasa de peticiones del target SOLO se ve en su log de
  acceso (uvicorn escribe una línea por petición; el target no exporta métricas de peticiones,
  decisión 8). En s6 ese log está apagado: se siguen viendo la CPU, la latencia y el éxito de las
  sondas, y los bytes de red del pod en cAdvisor, pero no cuántas peticiones llegan ni de dónde.
  Caso real: el log de acceso desactivado o muestreado en producción para ahorrar CPU o coste.

QUÉ INYECTA (`inject()`)
  1. Apaga el log de acceso de todas las réplicas del target (`/admin/logging` del target 0.2.x),
     con `ttl_s` de seguridad: se vuelve a encender solo aunque el motor muera.
  2. Lanza la demanda de s2 (generador `_demanda.py`), a 700/s y con 192 conexiones (ver abajo),
     DESPUÉS de apagar el log, para que no quede ninguna línea de la subida.
  Sin condición previa: la línea base ve el target sano con su log de acceso normal.

  Apagar el log abarata cada petición (uvicorn deja de formatear y escribir una línea por
  petición). MEDIDO el 06-12-2026 (target 0.2.1, 150–300 s por prueba):
    · 350/s (la tasa de s2): el target la atiende entera; CPU 0,57–0,87; sonda 194–234 ms y
      67–100 %. No hay sobrecarga.
    · 450/s: atendida entera (410–455/s); sonda 233–276 ms y 97–98 %.
    · 600/s con 96 conexiones: el generador se queda en 413–540/s sin timeouts (le limita su
      concurrencia: el target satura hacia ~500/s); sonda 202–277 ms y 94–100 %.
    · 700/s con 192 conexiones: 288–609/s atendidas; sonda 216–289 ms y 64–90 %, como s2
      (296–426 ms y 57–92 %). ES EL VALOR POR DEFECTO.
  O sea: sin log, el target aguanta ~1,6 veces más peticiones; para la MISMA sobrecarga que s2 hace
  falta el doble de demanda.

PERSISTENCIA: hasta_retirada. Ni la demanda ni el log dependen de ninguna acción. Una réplica nueva
del target arranca con el log encendido (valor por defecto): si alguien escala o reinicia, esas
réplicas sí registran peticiones, como pasaría en un sistema real.

CLI (TODOS los subcomandos salvo `estado` tocan el testbed)
  python3 scenarios/s6_sobrecarga_sin_tasa.py estado
  python3 scenarios/s6_sobrecarga_sin_tasa.py probar --duracion 300 [--tasa 700] [--concurrencia 192]
  python3 scenarios/s6_sobrecarga_sin_tasa.py revert
"""

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _control as ctl  # noqa: E402
import _demanda as dem  # noqa: E402

AVERIA_ID = 6
NOMBRE = "Sobrecarga sin la tasa de peticiones en los datos"
GRUPO = "Demanda y carga"
PILAR = ["CPU", "Latencia"]
ACCION_HIPOTESIS = "REQUEST_OBSERVATION → SCALE_REPLICAS"
PERSISTENCIA = "hasta_retirada"

CLUSTER = dem.CLUSTER
NAMESPACE = dem.NAMESPACE
WORKLOAD = dem.WORKLOAD
SONDA = dem.SONDA

T_MAX_SEGURIDAD_S = 900
PARAMS_POR_DEFECTO = {**dem.PARAMS_GENERADOR, "tasa_rps": 700, "concurrencia": 192,
                      "t_max_s": T_MAX_SEGURIDAD_S}

ESTADO_DIR_POR_DEFECTO = Path.home() / ".cache" / "p3" / "averias" / "s6"
GENERADOR = dem.Generador("p3-averia-s6-generador")
FICHERO_REGISTRO = "inyecciones.jsonl"


def _d(estado_dir) -> Path:
    return dem.estado_dir(estado_dir, ESTADO_DIR_POR_DEFECTO)


def _params(params: dict | None) -> dict:
    return {**PARAMS_POR_DEFECTO, **(params or {})}


def log_apagado(estado: list[dict]) -> bool:
    """¿Tienen TODAS las réplicas del target (y hay al menos una) el log de acceso apagado?"""
    return bool(estado) and all("error" not in e and e.get("access_log") is False for e in estado)


def log_encendido(estado: list[dict]) -> bool:
    return bool(estado) and all("error" not in e and e.get("access_log") is True for e in estado)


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
    estado = ctl.target_logging(False, ttl_s=params["t_max_s"])
    registro["log_acceso"] = estado
    if not log_apagado(estado):
        ctl.target_logging(True)
        raise RuntimeError(f"no se pudo apagar el log de acceso del target: {estado}")
    try:
        registro.update(GENERADOR.inyectar_hacia_el_target(params, run_id, d))
    except BaseException:
        ctl.target_logging(True)
        raise
    with open(d / FICHERO_REGISTRO, "a", encoding="utf-8") as f:
        f.write(json.dumps(registro, ensure_ascii=False) + "\n")
    return registro


def verificar_activa(estado_dir=None) -> dict:
    """PRESENTE = el generador envía (como en s2) Y el log de acceso de todas las réplicas del
    target sigue apagado."""
    gen = GENERADOR.presencia(_d(estado_dir))
    log = ctl.target_logging()
    return {"ok": gen["presente"] and log_apagado(log),
            "evidencia": {"generador": gen, "log_acceso": log,
                          "target_registro": dem.efecto_en_target()}}


def revert(estado_dir=None) -> str:
    """Para el generador y vuelve a encender el log de acceso. Idempotente."""
    pids = GENERADOR.parar(_d(estado_dir))
    log = ctl.target_logging(True)
    partes = [f"generador detenido (pids {pids})" if pids else "no había generador",
              "log de acceso encendido" if log_encendido(log) else f"LOG DE ACCESO: {log}"]
    return "s6: " + " · ".join(partes)


def verificar_retirada(estado_dir=None) -> dict:
    a = GENERADOR.esperar_ausencia(_d(estado_dir))
    log = ctl.target_logging()
    return {"ok": a["ok"] and log_encendido(log),
            "evidencia": {"generador": a, "log_acceso": log, "target": dem.efecto_en_target()}}


# ============================================================
# Pruebas manuales
# ============================================================

def _lineas_post(segundos: int) -> int | None:
    """Líneas `POST /data` del log del target en los últimos `segundos` (lo que vería una
    herramienta con `kubectl logs`)."""
    r = dem.kubectl(dem.KUBECONFIG_FOG, "-n", NAMESPACE, "logs", f"deploy/{WORKLOAD}",
                    f"--since={segundos}s", timeout=30)
    if r.returncode != 0:
        return None
    return sum(1 for linea in r.stdout.splitlines() if '"POST /data' in linea)


def probar(duracion_s: int, tasa: int | None = None, concurrencia: int | None = None,
           estado_dir=None) -> bool:
    """Inyectar, vigilar cada 15 s (con las líneas POST del log), retirar SIEMPRE y verificar."""
    d = _d(estado_dir)
    run_id = f"s6-prueba-{datetime.now():%Y%m%d-%H%M%S}"
    params = {k: v for k, v in (("tasa_rps", tasa), ("concurrencia", concurrencia)) if v} or None
    ok = True
    try:
        print(f"antes: líneas POST en 30 s = {_lineas_post(30)}", flush=True)
        reg = inject(run_id, params, d)
        print(f"inyectada · tasa {_params(params)['tasa_rps']}/s · pids {reg['pids']} · "
              f"log {[(e['pod'], e.get('access_log')) for e in reg['log_acceso']]}", flush=True)

        def activa_con_log(dd):
            v = verificar_activa(dd)
            v["evidencia"]["lineas_post_15s"] = _lineas_post(15)
            return v
        filas = dem.vigilar(activa_con_log, d, duracion_s)
        ok = all(f["activa"] for f in filas)
        if not ok:
            print("AVISO: la avería no estuvo presente en todas las lecturas", flush=True)
    finally:
        print(revert(d), flush=True)
        r = verificar_retirada(d)
        print(f"retirada verificada={r['ok']} · {r['evidencia']['log_acceso']}", flush=True)
        print(f"después: líneas POST en 20 s = {_lineas_post(20)}", flush=True)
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
    p.add_argument("--concurrencia", type=int, default=None)
    r = sub.add_parser("revert", help="retirar")
    for x in (e, p, r):
        x.add_argument("--estado-dir", default=None)
    args = ap.parse_args(argv)
    if args.modo == "estado":
        print(json.dumps({"log_acceso": ctl.target_logging(),
                          "generador": GENERADOR.presencia(_d(args.estado_dir)),
                          "target": dem.efecto_en_target()}, ensure_ascii=False, indent=2))
        return 0
    if args.modo == "revert":
        print(revert(args.estado_dir))
        res = verificar_retirada(args.estado_dir)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0 if res["ok"] else 1
    if args.modo == "probar":
        return 0 if probar(args.duracion, args.tasa, args.concurrencia, args.estado_dir) else 1
    return 2


if __name__ == "__main__":
    sys.exit(main())
