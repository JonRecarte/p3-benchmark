#!/usr/bin/env python3
"""
Avería 51 (fase A) · Nodo e infraestructura · Mantenimiento planificado: reinicio del nodo.

Pilar: QoS. Acción que la arregla (HIPÓTESIS del Excel): WAIT_NATIVE. Fuentes: Ford10; K8s-docs.
(En el Excel era la 52; el autor renumeró el 10-12-2026: el vaciado del nodo sale del catálogo.)

QUÉ INYECTA (decidido por el autor el 10-12-2026; CLAUDE.md §7.1, «Averías 50–52»)
  Un reinicio ORDENADO del nodo de fog, como en un mantenimiento: `systemctl reboot` como root,
  lanzado desacoplado con 2 s de espera para que el SSH vuelva antes de que se apague. Sin vaciar
  antes (con un nodo por cluster no habría adónde llevar los pods). fog cae y vuelve SOLO:
  lo correcto es esperar. `inject()` vuelve en cuanto la API de fog deja de contestar (el motor
  cuenta los instantes desde ahí).

PERSISTENCIA: transitoria, de duración NO controlable (dura lo que tarde fog en volver).
  `duracion_s` = la duración típica y `MARGEN_TRANSITORIA_S` = su variación (decidido por el autor
  el 10-12-2026: «transitoria con margen»). **85 ± 30 s** (opción A, decidida por el autor el
  10-12-2026 tras R32: fog volvió 80, 82 y 91 s después de volver `inject()`, que tardó 9,4–10,1 s;
  antes, 150 ± 90 provisionales). Ventana sin juzgar [55, 115] s: t030 activa, t120 y t300
  retirada (exige fog de vuelta, estructural, antes de 115 s).

ACTIVA = fog aún no ha vuelto (`_infra.vuelta(..., completa=False)` falso): el mismo arranque
(`boot_id`) o sin API, o sus scrapes, el nodo, el target o la pasarela aún no están. Un fallo de
lectura cuenta como «aún no ha vuelto».

RETIRADA = nada que deshacer: se espera a que fog vuelva del todo (`_infra.esperar_vuelta`, plazo
`PLAZO_VUELTA_S`), con otro `boot_id`, los ServiceExports y las dos sondas con la QoS del portón.
Si no vuelve, el motor marca RETIRADA_INSEGURA y bloquea la campaña: solo el autor puede arrancar
la VM desde el host.

SCRAPES_CORTADOS: todos los de fog (motor/salud.py). Sin demanda de fondo (decidido por el autor).

CLI (todos los subcomandos salvo `estado` tocan el testbed)
  python3 scenarios/s51_reinicio_nodo.py estado
  python3 scenarios/s51_reinicio_nodo.py probar --base 60 --observar 400
  python3 scenarios/s51_reinicio_nodo.py revert            (solo espera a que fog vuelva)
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
import _nodo as nodo  # noqa: E402
import _ram as ram  # noqa: E402

AVERIA_ID = 51
NOMBRE = "Mantenimiento planificado: reinicio del nodo"
GRUPO = "Nodo e infraestructura"
PILAR = ["QoS"]
ACCION_HIPOTESIS = "WAIT_NATIVE"
PERSISTENCIA = "transitoria"

CLUSTER = dem.CLUSTER
NAMESPACE = dem.NAMESPACE
WORKLOAD = dem.WORKLOAD
SONDA = dem.SONDA

T_MAX_SEGURIDAD_S = 900
SCRAPES_CORTADOS = {"fog": "todos"}
MARGEN_TRANSITORIA_S = 30                        # R32: vuelta a los 80–91 s (opción A, 10-12)

PARAMS_POR_DEFECTO = {"duracion_s": 85}          # R32 (opción A del autor, 10-12-2026)

PLAZO_CAIDA_S = 180                              # la API de fog tiene que dejar de contestar
PLAZO_VUELTA_S = 900

ESTADO_DIR_POR_DEFECTO = ram.estado_dir_por_defecto("s51")
FICHERO_REGISTRO = "inyecciones.jsonl"
FICHERO_REINICIO = "reinicio.json"
FICHERO_VUELTA = "vuelta.json"

SCRIPT_REINICIO = ("setsid sh -c 'sleep 2; systemctl reboot' >/dev/null 2>&1 </dev/null &\n"
                   'echo "reinicio en 2 s"\n')


def _d(estado_dir) -> Path:
    return dem.estado_dir(estado_dir, ESTADO_DIR_POR_DEFECTO)


def _params(params: dict | None) -> dict:
    p = {**PARAMS_POR_DEFECTO, **(params or {})}
    d = float(p["duracion_s"])
    if not MARGEN_TRANSITORIA_S < d < T_MAX_SEGURIDAD_S:
        raise ValueError(f"duracion_s={d} fuera de ({MARGEN_TRANSITORIA_S}, {T_MAX_SEGURIDAD_S})")
    p["duracion_s"] = d
    return p


def duracion_s(params: dict | None = None) -> float:
    """Contrato de persistencia «transitoria» (con `MARGEN_TRANSITORIA_S` propio)."""
    return _params(params)["duracion_s"]


def _boot_id_antes(estado_dir) -> str | None:
    if estado_dir is None:
        return None
    try:
        return json.loads((_d(estado_dir) / FICHERO_REINICIO).read_text(encoding="utf-8")
                          ).get("boot_id_antes")
    except (OSError, ValueError):
        return None


def _esperar_caida(plazo_s: float | None = None, cada_s: float = 2) -> dict:
    """La API de fog deja de contestar dos lecturas seguidas."""
    plazo_s = PLAZO_CAIDA_S if plazo_s is None else plazo_s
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
    antes = infra.vuelta(completa=False)
    if not antes["ok"]:
        raise RuntimeError(f"fog no está entero antes de reiniciarlo: {json.dumps(antes, default=str)}")
    b = infra.boot_id()
    if not b:
        raise RuntimeError("no se pudo leer el boot_id de fog: no se reinicia")
    ctl.guardar_params(d, p)
    (d / FICHERO_REINICIO).write_text(json.dumps({"boot_id_antes": b, "t": infra.ahora_iso()}),
                                      encoding="utf-8")
    registro = {"run_id": run_id, "averia_id": AVERIA_ID, "nombre": NOMBRE, "cluster": CLUSTER,
                "params": p, "boot_id_antes": b, "antes": infra.registro_efecto(),
                "t_inject": infra.ahora_iso()}
    try:
        r = nodo.sudo(infra.NODO, SCRIPT_REINICIO, timeout=30)
        registro["reinicio"] = {"codigo": r.returncode, "salida": (r.stdout or "").strip()[:200],
                                "error": (r.stderr or "").strip()[:200], "t": infra.ahora_iso()}
        if r.returncode != 0:
            raise RuntimeError(f"no se pudo lanzar el reinicio de fog: {json.dumps(registro['reinicio'])}")
        registro["caida"] = _esperar_caida()
        if not registro["caida"]["ok"]:
            raise RuntimeError(f"la API de fog sigue contestando {PLAZO_CAIDA_S} s después de "
                               "lanzar el reinicio")
    finally:
        with open(d / FICHERO_REGISTRO, "a", encoding="utf-8") as f:
            f.write(json.dumps(registro, ensure_ascii=False, default=str) + "\n")
    return registro


def verificar_activa(estado_dir=None) -> dict:
    """Activa = fog aún no ha vuelto (ver el docstring)."""
    b = _boot_id_antes(estado_dir)
    v = infra.vuelta(b, completa=False)
    return {"ok": not v["ok"], "evidencia": {"vuelta": v, "boot_id_antes": b,
                                             **infra.registro_efecto()}}


def revert(estado_dir=None) -> str:
    """Nada que deshacer: espera a que fog vuelva del todo. Idempotente."""
    b = _boot_id_antes(estado_dir)
    v = infra.esperar_vuelta(PLAZO_VUELTA_S, b)
    if estado_dir is not None:
        (_d(estado_dir) / FICHERO_VUELTA).write_text(
            json.dumps(v, ensure_ascii=False, default=str), encoding="utf-8")
    return ("s51: " + (f"fog de vuelta ({v['t_s']} s esperando en la retirada)" if v["ok"] else
                       f"FOG NO HA VUELTO en {v['t_s']} s: "
                       f"{json.dumps(v['ultima'], default=str)[:400]}"))


def verificar_retirada(estado_dir=None) -> dict:
    """fog de vuelta del todo (con otro boot_id si hubo reinicio); espera hasta 60 s más."""
    b = _boot_id_antes(estado_dir)
    v = infra.esperar_vuelta(60, b)
    return {"ok": v["ok"], "evidencia": {"vuelta": v, "boot_id_antes": b}}


# ============================================================
# Prueba (TOCA EL TESTBED)
# ============================================================

def probar(base_s: int, observar_s: int, cada_s: int = 10) -> bool:
    """base → inject → lecturas cada `cada_s` hasta que fog vuelve (o `observar_s`) → revert. La
    vuelta (estructural) en cada lectura da la duración real del reinicio."""
    import signal
    for s in (signal.SIGTERM, signal.SIGINT):
        signal.signal(s, ram._interrumpir)
    d = _d(None)
    for f in (FICHERO_REINICIO, FICHERO_VUELTA):
        (d / f).unlink(missing_ok=True)
    run_id = f"s51-prueba-{time.strftime('%Y%m%d-%H%M%S')}"
    ok = True
    t0 = time.monotonic()
    try:
        while time.monotonic() - t0 < base_s:
            time.sleep(15)
            print(json.dumps({"t_s": int(time.monotonic() - t0), "fase": "base",
                              **infra.registro_efecto()}, ensure_ascii=False, default=str),
                  flush=True)
        t_ini = time.monotonic()
        reg = inject(run_id, None, d)
        t_inj = time.monotonic() - t_ini
        print(f"inyectada en {t_inj:.1f} s: "
              f"{json.dumps({k: reg.get(k) for k in ('reinicio', 'caida')}, default=str)}",
              flush=True)
        t1 = time.monotonic()
        primera_vuelta = None
        while time.monotonic() - t1 < observar_s:
            time.sleep(cada_s)
            v = verificar_activa(d)
            t = int(time.monotonic() - t1)
            if not v["ok"] and primera_vuelta is None:
                primera_vuelta = t
            print(json.dumps({"t_s": t, "fase": "averia", "activa": v["ok"], **v["evidencia"]},
                             ensure_ascii=False, default=str), flush=True)
        print(f"fog de vuelta (estructural) a los {primera_vuelta} s de volver inject()"
              if primera_vuelta is not None else
              f"AVISO: fog no volvió en {observar_s} s", flush=True)
        ok = primera_vuelta is not None
    except ram.Interrumpida as e:
        print(f"INTERRUMPIDA ({e}): se espera a fog", flush=True)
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
    p = sub.add_parser("probar", help="reiniciar fog y observar (TOCA EL TESTBED)")
    p.add_argument("--base", type=int, default=60)
    p.add_argument("--observar", type=int, default=400)
    sub.add_parser("revert", help="esperar a que fog vuelva")
    args = ap.parse_args(argv)
    if args.modo == "estado":
        print(json.dumps({"boot_id": infra.boot_id(), "vuelta": infra.vuelta(),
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
