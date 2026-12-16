#!/usr/bin/env python3
"""
Avería 38 (fase A) · Proceso bloqueado o caído · Proceso congelado.

Pilar: QoS, Latencia. Acción que la arregla (HIPÓTESIS del Excel): corto, WAIT_NATIVE; largo, a
medir. Fuentes: FailSlow18; Yan25; P1 (S11). Requisito del Excel: «Barrido de duraciones».

QUÉ INYECTA (diseño aprobado por el autor el 09-12-2026, decisiones W5 y W7; CLAUDE.md §7.1)
  1. CONDICIÓN PREVIA (`preparar()`, antes de la guardia): la DEMANDA DE FONDO (W7).
  2. AVERÍA: desde el host de fog, como root (`sudo`, contraseña por la entrada estándar), SIGSTOP
     a todos los procesos del contenedor del target (`_proceso.congelar()`): el proceso deja de
     ejecutarse entero (peticiones, sondas, registro). En el mismo paso queda en fog un proceso
     desacoplado que, pasados `duracion_s`, les manda SIGCONT: la avería se retira SOLA aunque el
     motor muera. Lo que pase mientras tanto lo decide Kubernetes: con la readiness (cada 5 s,
     timeout 5 s) el pod sale de los endpoints; con la liveness (cada 10 s, timeout 5 s, 3 fallos)
     el kubelet lo mata a los ~25–35 s (el SIGTERM queda pendiente en un proceso parado; el SIGKILL
     llega tras la gracia de 30 s) y lo reinicia.
  Duraciones (decididas por el autor el 10-12-2026): 25 s, corto y por defecto (se reanuda
  antes de t030 sin reinicio: medido 0 reinicios) y 90 s, largo (t030 lo ve congelado; la
  liveness lo mata a los ~60 s, salida 137, antes del SIGCONT: medido). 8 s descartado: como
  25 s, se reanuda antes de t030 y solo deja un rastro más flojo.
  MEDIDO EN LOCAL (09-12-2026, Docker): SIGSTOP y SIGCONT desde el host llegan al proceso
  principal del contenedor (PID 1 en su espacio de PIDs: el kernel entrega SIGSTOP aunque no
  tenga manejador); estado T y vuelta a S.

PERSISTENCIA: transitoria (`duracion_s(params)`). El motor exige «activa» antes de
`duracion_s` − 5 s y «retirada» después de `duracion_s` + 5 s (los instantes se cuentan desde que
vuelve `inject()`). Con 8 y 25 s, los tres instantes (t030, t120, t300) caen ya retirada; con 90 s,
t030 cae activa. `revert()` corta la espera, manda SIGCONT siempre y para la demanda.

PRESENTE = algún proceso del contenedor del target en estado T (parado) Y la demanda de fondo
envía. Como registro: el proceso que reanuda, los reinicios y el último fin del contenedor, y el
efecto en el target. RASTRO: si el kubelet lo reinicia, el contador de reinicios del pod queda
subido (no se recrea el pod al retirar).

CLI (todos los subcomandos salvo `estado` tocan el testbed)
  python3 scenarios/s38_proceso_congelado.py estado
  python3 scenarios/s38_proceso_congelado.py probar --duracion-congelado 25 --base 60 --observar 180
  python3 scenarios/s38_proceso_congelado.py revert
"""

import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _control as ctl  # noqa: E402
import _demanda as dem  # noqa: E402
import _despliegue as desp  # noqa: E402
import _proceso as proc  # noqa: E402
import _ram as ram  # noqa: E402

AVERIA_ID = 38
NOMBRE = "Proceso congelado"
GRUPO = "Proceso bloqueado o caído"
PILAR = ["QoS", "Latencia"]
ACCION_HIPOTESIS = "corto: WAIT_NATIVE; largo: a medir"
PERSISTENCIA = "transitoria"

CLUSTER = dem.CLUSTER
NAMESPACE = dem.NAMESPACE
WORKLOAD = dem.WORKLOAD
SONDA = dem.SONDA

T_MAX_SEGURIDAD_S = 900
DURACIONES_BARRIDO = (25, 90)                         # corto (por defecto) y largo; 10-12-2026

PARAMS_POR_DEFECTO = {
    "duracion_s": 25,
    "fondo_rps": dem.PARAMS_FONDO["tasa_rps"],        # 100/s desde el 10-12-2026 (M1)
}

ESTADO_DIR_POR_DEFECTO = ram.estado_dir_por_defecto("s38")
FICHERO_REGISTRO = "inyecciones.jsonl"
FICHERO_PIDS = "congelados.json"
T_COMPROBAR_S = 10                                    # inject(): hasta ver los procesos en T


def _d(estado_dir) -> Path:
    return dem.estado_dir(estado_dir, ESTADO_DIR_POR_DEFECTO)


def _params(params: dict | None) -> dict:
    p = {**PARAMS_POR_DEFECTO, **(params or {})}
    d = float(p["duracion_s"])
    if not 1 <= d < T_MAX_SEGURIDAD_S:
        raise ValueError(f"duracion_s={d} fuera de [1, {T_MAX_SEGURIDAD_S})")
    p["duracion_s"] = d
    return p


def duracion_s(params: dict | None = None) -> float:
    """Contrato de persistencia «transitoria»: cuánto dura la avería desde la inyección."""
    return _params(params)["duracion_s"]


def _guardar_pids(d: Path, pids: list[int]) -> None:
    (d / FICHERO_PIDS).write_text(json.dumps({"pids": pids, "t": dem.ahora_iso()}))


def _leer_pids(d: Path) -> list[int]:
    try:
        return [int(x) for x in json.loads((d / FICHERO_PIDS).read_text()).get("pids", [])]
    except (OSError, ValueError):
        return []


# ============================================================
# Interfaz del motor
# ============================================================

def preparar(params: dict | None = None, estado_dir=None) -> dict:
    """CONDICIÓN PREVIA, antes de la guardia: lanza la demanda de fondo."""
    return {"t": dem.ahora_iso(), "antes": dem.efecto_en_target(),
            "fondo": ram.lanzar_fondo("s38", _params(params))}


def inject(run_id: str, params: dict | None = None, estado_dir=None) -> dict:
    d = _d(estado_dir)
    p = _params(params)
    fondo = ram.exigir_fondo()
    if not desp.en_canonico(desp.estado())["ok"]:
        raise RuntimeError("el target no está en su estado canónico antes de inyectar")
    vivos = proc.pods_vivos()
    procs = proc.procesos(vivos)
    if not procs or not all(x.get("ok") and x.get("procesos") for x in procs):
        raise RuntimeError(f"no se pudieron leer los procesos del target en fog: {json.dumps(procs)[:400]}")
    if proc.parados(procs) or proc.reanudador()["pids"]:
        raise RuntimeError("ya había procesos del target parados o un reanudador antes de inyectar")
    pids = proc.todos_los_pids(procs)
    ctl.guardar_params(d, p)
    _guardar_pids(d, pids)
    registro = {
        "run_id": run_id, "averia_id": AVERIA_ID, "nombre": NOMBRE,
        "cluster": CLUSTER, "namespace": NAMESPACE, "workload": WORKLOAD, "params": p,
        "antes": dem.efecto_en_target(), "fondo": ram.fondo_resumen(fondo),
        "procesos_antes": procs, "t_inject": dem.ahora_iso(),
    }
    c = proc.congelar(pids, p["duracion_s"])
    registro["congelar"] = c
    registro["t_congelado"] = dem.ahora_iso()
    t0 = time.monotonic()
    despues = []
    while c["codigo"] == 0 and time.monotonic() - t0 < T_COMPROBAR_S:
        despues = proc.procesos(vivos)
        if set(pids) <= set(proc.parados(despues)):
            break
        time.sleep(1)
    registro["procesos_despues"] = despues
    registro["reanudador"] = proc.reanudador()
    with open(d / FICHERO_REGISTRO, "a", encoding="utf-8") as f:
        f.write(json.dumps(registro, ensure_ascii=False) + "\n")
    if c["codigo"] != 0 or not set(pids) <= set(proc.parados(despues)):
        raise RuntimeError(f"no se congelaron todos los procesos del target: {json.dumps(c)} · "
                           f"{json.dumps(despues)[:300]}")
    return registro


def verificar_activa(estado_dir=None) -> dict:
    procs = proc.procesos()
    parados = proc.parados(procs)
    fondo = dem.FONDO.presencia()
    return {"ok": bool(parados) and fondo["presente"],
            "evidencia": {"parados": parados, "procesos": procs, "reanudador": proc.reanudador(),
                          "fondo": ram.fondo_resumen(fondo), "target_registro": dem.efecto_en_target()}}


def revert(estado_dir=None) -> str:
    """Corta la espera del reanudador, manda SIGCONT a los procesos congelados y a los del
    contenedor actual, para la demanda y deja el target canónico. Idempotente."""
    d = _d(estado_dir)
    if estado_dir is not None:
        dem.FONDO.copiar_registro(d)
    r = c = None
    lectura = None
    try:
        try:
            actuales = proc.todos_los_pids(proc.procesos())
        except Exception as e:  # noqa: BLE001 — se reanudan al menos los congelados al inyectar
            actuales, lectura = [], repr(e)[:200]
        c = proc.reanudar(sorted(set(_leer_pids(d)) | set(actuales)))
    finally:
        try:
            pids = dem.FONDO.parar()
        finally:
            r = desp.restaurar()
    partes = ["procesos reanudados" if c and c["codigo"] == 0 else f"REANUDAR FALLÓ: {json.dumps(c)}",
              f"(sin leer los procesos actuales: {lectura})" if lectura else "",
              f"demanda de fondo detenida (pids {pids})" if pids else "no había demanda de fondo",
              f"target devuelto al estado canónico en {r.get('tardo_s')} s" if r.get("cambio")
              else ("target ya canónico" if r.get("ok") else "")]
    if not r.get("ok"):
        partes.append(f"TARGET NO RESTAURADO: {json.dumps(r.get('coincide'))}")
    return "s38: " + " · ".join(x for x in partes if x)


def verificar_retirada(estado_dir=None) -> dict:
    """Retirada = ningún proceso del target parado, sin reanudador pendiente, sin demanda de fondo
    y el target canónico."""
    a = dem.FONDO.esperar_ausencia()
    procs = proc.procesos()
    leidos = bool(procs) and all(x.get("ok") for x in procs)
    parados = proc.parados(procs)
    rean = proc.reanudador()
    e = desp.estado()
    c = desp.en_canonico(e)
    ok = (a["ok"] and leidos and not parados and rean["ok"] and not rean["pids"]
          and c["ok"] and c["pods_viejos_borrandose"] == 0)
    return {"ok": ok, "evidencia": {"fondo": a, "procesos": procs, "parados": parados,
                                    "reanudador": rean, "despliegue": c, "pods": e["pods"],
                                    "target": dem.efecto_en_target()}}


# ============================================================
# Prueba (TOCA EL TESTBED)
# ============================================================

def probar(duracion: float, base_s: int, observar_s: int, cada_s: int = 5) -> bool:
    """preparar → base → inject → lecturas cada `cada_s` durante `observar_s` juzgadas con el
    contrato de la transitoria → revert (siempre)."""
    import signal

    def cortar(signum, frame):
        raise ram.Interrumpida(f"señal {signum}")

    for s in (signal.SIGTERM, signal.SIGINT):
        signal.signal(s, cortar)
    params = {"duracion_s": duracion}
    d = _d(None)
    run_id = f"s38-prueba-{time.strftime('%Y%m%d-%H%M%S')}"
    ok = True
    try:
        print(f"preparada: {json.dumps(preparar(params).get('fondo'), default=str)[:400]}", flush=True)
        time.sleep(base_s)
        t_ini = time.monotonic()
        reg = inject(run_id, params, d)
        t_inj = time.monotonic() - t_ini
        print(f"inyectada en {t_inj:.1f} s: {json.dumps(reg.get('congelar'), default=str)} · "
              f"reanudador {reg.get('reanudador')}", flush=True)
        t0 = time.monotonic()
        while time.monotonic() - t0 < observar_s:
            time.sleep(cada_s)
            t = time.monotonic() - t0
            v = verificar_activa(d)
            if t + t_inj < duracion - 5:
                esperada = True
            elif t > duracion + 5:
                esperada = False
            else:
                esperada = None
            ev = v["evidencia"]
            tr = ev["target_registro"]
            pods = [{k: x.get(k) for k in ("pod", "listo", "reinicios", "ultimo_fin", "ultimo_codigo")}
                    for x in ev["procesos"]]
            fila = {"t_s": round(t), "activa": v["ok"], "esperada": esperada,
                    "parados": len(ev["parados"]), "reanudador": ev["reanudador"].get("pids"),
                    "pods": pods, "fondo_ok_por_s": ev["fondo"].get("ok_por_s"),
                    **{f"target_{k}": tr.get(k) for k in ("exito_sonda_pct", "latencia_sonda_ms",
                                                          "listos", "reinicios")}}
            print(json.dumps(fila, ensure_ascii=False, default=str), flush=True)
            if esperada is not None and esperada != v["ok"]:
                ok = False
        if not ok:
            print("AVISO: alguna lectura no cumplió el contrato de la transitoria", flush=True)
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
    p = sub.add_parser("probar", help="congelar y observar (TOCA EL TESTBED)")
    p.add_argument("--duracion-congelado", type=float, default=PARAMS_POR_DEFECTO["duracion_s"])
    p.add_argument("--base", type=int, default=60)
    p.add_argument("--observar", type=int, default=180)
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
    return 0 if probar(args.duracion_congelado, args.base, args.observar) else 1


if __name__ == "__main__":
    sys.exit(main())
