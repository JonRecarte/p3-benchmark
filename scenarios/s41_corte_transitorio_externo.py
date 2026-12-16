#!/usr/bin/env python3
"""
Avería 41 (fase A) · Dependencias externas y certificados · Corte transitorio del servicio
externo.

Pilar: QoS. Acción que la arregla (HIPÓTESIS del Excel): NO_ACTION. Fuentes: Ghosh22; Yan25.
Requisito del Excel: «Barrido de duraciones».

QUÉ INYECTA (decidido por el autor el 10-12-2026; CLAUDE.md §7.1, averías 40–42)
  Lo mismo que la avería 40 (el registro de fuentes se cuelga: `docker pause`; el target 0.5.0
  responde 503 a los 2 s al caducar su caché de 20 s), pero CON FIN: en el mismo paso queda en
  management un proceso desacoplado que reanuda el registro a los `duracion_s`. La avería se
  retira SOLA aunque el motor muera. Mientras dura es indistinguible de la 40 a propósito (como
  s3 de s2).
  Duraciones (PROVISIONALES hasta medirlas): 30, 90 (por defecto) y 240 s. Con la caché de 20 s,
  un corte de menos de ~20 s puede no notarse en una fuente que acabe de validar (inferencia).

PERSISTENCIA: transitoria (`duracion_s(params)`). El motor exige «activa» antes de
`duracion_s` − 5 s y «retirada» después de `duracion_s` + 5 s (instantes contados desde que vuelve
`inject()`). Con 90 s: t030 activa, t120 y t300 retirada. `revert()` cancela la reanudación
pendiente, reanuda y para la demanda.

PRESENTE = el contenedor del registro en pausa Y la demanda de fondo envía (como la 40).

CLI (todos los subcomandos salvo `estado` tocan el testbed)
  python3 scenarios/s41_corte_transitorio_externo.py estado
  python3 scenarios/s41_corte_transitorio_externo.py probar --duracion-corte 90 --base 60 --observar 240
  python3 scenarios/s41_corte_transitorio_externo.py revert
"""

import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _control as ctl  # noqa: E402
import _demanda as dem  # noqa: E402
import _ram as ram  # noqa: E402
import s40_servicio_externo_caido as s40  # noqa: E402

AVERIA_ID = 41
NOMBRE = "Corte transitorio del servicio externo"
GRUPO = "Dependencias externas y certificados"
PILAR = ["QoS"]
ACCION_HIPOTESIS = "NO_ACTION"
PERSISTENCIA = "transitoria"

CLUSTER = dem.CLUSTER
NAMESPACE = dem.NAMESPACE
WORKLOAD = dem.WORKLOAD
SONDA = dem.SONDA

T_MAX_SEGURIDAD_S = 900
DURACIONES_BARRIDO = (30, 90, 240)                    # PROVISIONAL (10-12-2026)

PARAMS_POR_DEFECTO = {
    "duracion_s": 90,
    "fondo_rps": dem.PARAMS_FONDO["tasa_rps"],        # 100/s desde el 10-12-2026 (M1)
}

ESTADO_DIR_POR_DEFECTO = ram.estado_dir_por_defecto("s41")
FICHERO_REGISTRO = s40.FICHERO_REGISTRO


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


# ============================================================
# Interfaz del motor
# ============================================================

def preparar(params: dict | None = None, estado_dir=None) -> dict:
    """CONDICIÓN PREVIA, antes de la guardia: lanza la demanda de fondo."""
    return {"t": dem.ahora_iso(), "antes": dem.efecto_en_target(),
            "fondo": ram.lanzar_fondo("s41", _params(params))}


def inject(run_id: str, params: dict | None = None, estado_dir=None) -> dict:
    d = _d(estado_dir)
    p = _params(params)
    fondo = s40.comprobar_antes()
    ctl.guardar_params(d, p)
    registro = {
        "run_id": run_id, "averia_id": AVERIA_ID, "nombre": NOMBRE,
        "cluster": CLUSTER, "namespace": NAMESPACE, "workload": WORKLOAD, "params": p,
        "antes": s40.registro_efecto(), "fondo": ram.fondo_resumen(fondo),
        "t_inject": dem.ahora_iso(),
    }
    return s40.colgar(d, registro, p["duracion_s"])


def verificar_activa(estado_dir=None) -> dict:
    return s40.presencia(_d(estado_dir))


def revert(estado_dir=None) -> str:
    """Cancela la reanudación pendiente, reanuda el registro y para la demanda. Idempotente."""
    return s40.retirar("s41", estado_dir)


def verificar_retirada(estado_dir=None) -> dict:
    return s40.retirada(estado_dir)


# ============================================================
# Prueba (TOCA EL TESTBED)
# ============================================================

def probar(duracion: float, base_s: int, observar_s: int, cada_s: int = 10) -> bool:
    """preparar → base → inject → lecturas cada `cada_s` durante `observar_s`, juzgadas con el
    contrato de la transitoria → revert (siempre)."""
    import signal

    def cortar(signum, frame):
        raise ram.Interrumpida(f"señal {signum}")

    for s in (signal.SIGTERM, signal.SIGINT):
        signal.signal(s, cortar)
    params = {"duracion_s": duracion}
    d = _d(None)
    run_id = f"s41-prueba-{time.strftime('%Y%m%d-%H%M%S')}"
    ok = True
    try:
        print(f"preparada: {json.dumps(preparar(params).get('fondo'), default=str)[:400]}", flush=True)
        time.sleep(base_s)
        t_ini = time.monotonic()
        reg = inject(run_id, params, d)
        t_inj = time.monotonic() - t_ini
        print(f"inyectada en {t_inj:.1f} s: {json.dumps(reg.get('pausar'), default=str)} · "
              f"reanudación {reg.get('reanudacion')}", flush=True)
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
            tr = ev["target"]
            fuentes = [{k: x.get(k) for k in ("failures", "last_error", "last_ok_age_s")}
                       for x in ev["target_fuentes"]["replicas"]]
            fila = {"t_s": round(t), "activa": v["ok"], "esperada": esperada,
                    "contenedor": ev["contenedor"].get("estado"), "reanudadores": ev["reanudadores"],
                    "fuentes": fuentes, "fondo": {k: ev["fondo"].get(k) for k in
                                                  ("ok_por_s", "intentos_por_s", "timeouts")},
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
    p = sub.add_parser("probar", help="cortar y observar (TOCA EL TESTBED)")
    p.add_argument("--duracion-corte", type=float, default=PARAMS_POR_DEFECTO["duracion_s"])
    p.add_argument("--base", type=int, default=60)
    p.add_argument("--observar", type=int, default=240)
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
    return 0 if probar(args.duracion_corte, args.base, args.observar) else 1


if __name__ == "__main__":
    sys.exit(main())
