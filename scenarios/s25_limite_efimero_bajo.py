#!/usr/bin/env python3
"""
Avería 25 (fase A) · Disco · Límite de almacenamiento temporal del pod demasiado bajo; Kubernetes
lo expulsa.

Pilar: Disco. Acción que la arregla (HIPÓTESIS del Excel): SET_POD_LIMITS (que debe incluir el
almacenamiento temporal; contracts todavía no lo refleja). Fuente: Komodor-SCALE26.

QUÉ INYECTA (diseño aprobado por el autor el 08-12-2026; CLAUDE.md §7.1)
  1. CONDICIÓN PREVIA (`preparar()`, antes de la guardia): la DEMANDA DE FONDO (`_disco`).
  2. AVERÍA: un cambio de configuración «ajusta» el almacenamiento temporal (`ephemeral-storage`)
     del target por debajo de lo que usa (como la 15 con la memoria): límite =
     `efimero_limite_mi` y petición = mín(límite, la canónica). La 0.3.0 escribe, 5 s después de
     arrancar, una caché de referencia de 48 MB en `/tmp` (a 2 MB/s); cuando el uso pasa del
     límite, el kubelet EXPULSA el pod (`Evicted`, «ephemeral local storage usage exceeds the
     given limit»), el ReplicaSet crea otro y vuelve a pasar. Se hace en Karmada
     (`_despliegue.py`), que lo propaga a fog con un rolling update: el pod nuevo tiene que llegar
     a Ready antes de pasarse del límite.
  MEDIDO (08-12-2026, 32Mi, con el fondo): rolling update en 20 s; después, un pod nuevo cada
  ~30 s (10 en 316 s), sonda 58–85 %, fondo entre 0,6 y 120 correctas/s. Los pods expulsados
  quedan «Failed/Evicted» o «Succeeded/Completed» (el contenedor sale con 0 al SIGTERM): 4 y 6.

PERSISTENCIA: hasta_retirada. `revert()` para la demanda, devuelve el target a su estado
canónico y borra los pods expulsados, en las dos fases (`_despliegue.FASES_TERMINADAS`; si no, la
pregunta «base» del run siguiente los vería).

PRESENTE = el límite bajo está EN VIGOR (Karmada, fog y todos los pods vivos lo llevan, estén o
no listos) Y la demanda de fondo envía. Los pods expulsados se guardan como registro.

CLI (todos los subcomandos salvo `estado` tocan el testbed)
  python3 scenarios/s25_limite_efimero_bajo.py estado
  python3 scenarios/s25_limite_efimero_bajo.py probar --limite 32 --base 60 --duracion 300
  python3 scenarios/s25_limite_efimero_bajo.py revert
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
import _disco as disco  # noqa: E402
import _ram as ram  # noqa: E402

AVERIA_ID = 25
NOMBRE = "Límite de almacenamiento temporal del pod demasiado bajo; Kubernetes lo expulsa"
GRUPO = "Disco"
PILAR = ["Disco"]
ACCION_HIPOTESIS = "SET_POD_LIMITS"
PERSISTENCIA = "hasta_retirada"

CLUSTER = disco.CLUSTER
NAMESPACE = disco.NAMESPACE
WORKLOAD = disco.WORKLOAD
SONDA = dem.SONDA

T_MAX_SEGURIDAD_S = 900
T_DESPLIEGUE_S = 420           # como s15: el pod nuevo puede caer antes de quedar listo

PARAMS_POR_DEFECTO = {
    "efimero_limite_mi": 32,                          # R10 (08-12-2026): expulsión en bucle
    "fondo_rps": dem.PARAMS_FONDO["tasa_rps"],        # 100/s desde el 10-12-2026 (M1)
}

ESTADO_DIR_POR_DEFECTO = disco.estado_dir_por_defecto("s25")
FICHERO_REGISTRO = "inyecciones.jsonl"


def _d(estado_dir) -> Path:
    return dem.estado_dir(estado_dir, ESTADO_DIR_POR_DEFECTO)


def _params(params: dict | None) -> dict:
    return {**PARAMS_POR_DEFECTO, **(params or {})}


def _efimero(p: dict) -> dict:
    return {"efimero_limite_mi": p["efimero_limite_mi"],
            "efimero_peticion_mi": min(p["efimero_limite_mi"], desp.EFIMERO_PETICION_CANONICA_MI)}


def _coincide(e: dict, p: dict) -> dict:
    return desp.coincide(e, desp.IMAGEN_SANA, desp.CPU_LIMITE_CANONICO_M, **_efimero(p))


def esperar_en_vigor(p: dict, max_s: float) -> dict:
    """Espera a que el límite bajo esté en vigor en Karmada, fog y todos los pods vivos, sin pods
    viejos borrándose. No exige que estén listos: el kubelet los expulsa en bucle."""
    t0 = time.monotonic()
    e, c = {}, {"en_vigor": False}
    while time.monotonic() - t0 < max_s:
        e = desp.estado()
        c = _coincide(e, p)
        if c["en_vigor"] and c["pods_viejos_borrandose"] == 0:
            return {"ok": True, "tardo_s": round(time.monotonic() - t0, 1), "coincide": c, "estado": e}
        time.sleep(3)
    return {"ok": False, "tardo_s": round(time.monotonic() - t0, 1), "coincide": c, "estado": e}


# ============================================================
# Interfaz del motor
# ============================================================

def preparar(params: dict | None = None, estado_dir=None) -> dict:
    """CONDICIÓN PREVIA, antes de la guardia: lanza la demanda de fondo."""
    return disco.preparar_fondo("s25", _params(params))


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
        "antes": disco.efecto_disco(), "fondo": ram.fondo_resumen(fondo),
        "t_inject": dem.ahora_iso(),
    }
    registro["parche"] = desp.parchear(**_efimero(p))
    r = esperar_en_vigor(p, T_DESPLIEGUE_S)
    registro["despliegue"] = {k: r.get(k) for k in ("ok", "tardo_s", "coincide")}
    registro["revision_fog"] = (r.get("estado") or {}).get("fog", {}).get("revision")
    with open(d / FICHERO_REGISTRO, "a", encoding="utf-8") as f:
        f.write(json.dumps(registro, ensure_ascii=False) + "\n")
    if not r["ok"]:
        raise RuntimeError(f"el límite nuevo no quedó en vigor en {r['tardo_s']} s: "
                           f"{json.dumps(r.get('coincide'))}")
    return registro


def verificar_activa(estado_dir=None) -> dict:
    p = ctl.leer_params(_d(estado_dir), PARAMS_POR_DEFECTO)
    e = desp.estado()
    c = _coincide(e, p)
    fondo = dem.FONDO.presencia()
    return {"ok": c["en_vigor"] and fondo["presente"],
            "evidencia": {"despliegue": c, "pods": e["pods"],
                          "expulsados": desp.expulsados(e), "fondo": ram.fondo_resumen(fondo),
                          "target_registro": dem.efecto_en_target()}}


def revert(estado_dir=None) -> str:
    """Para la demanda, devuelve el target a su estado canónico y borra los pods expulsados.
    Idempotente."""
    if estado_dir is not None:
        dem.FONDO.copiar_registro(_d(estado_dir))
    try:
        pids = dem.FONDO.parar()
    finally:
        try:
            r = desp.restaurar()
        finally:
            b = desp.borrar_expulsados()
    partes = [f"demanda de fondo detenida (pids {pids})" if pids else "no había demanda de fondo",
              f"target restaurado (canónico) en {r.get('tardo_s')} s" if r.get("cambio")
              else ("target ya canónico" if r.get("ok") else ""),
              f"{len(b['borrados'])} pods expulsados borrados" if b.get("borrados") else ""]
    if not r.get("ok"):
        partes.append(f"TARGET NO RESTAURADO: {json.dumps(r.get('coincide'))}")
    if b.get("error"):
        partes.append(f"NO SE PUDIERON BORRAR LOS EXPULSADOS: {b['error']}")
    return "s25: " + " · ".join(x for x in partes if x)


def verificar_retirada(estado_dir=None) -> dict:
    """Retirada = sin demanda de fondo, el target entero en su estado canónico (sin pods viejos
    borrándose) y ningún pod expulsado del target en fog."""
    a = dem.FONDO.esperar_ausencia()
    e = desp.estado()
    c = desp.en_canonico(e)
    ex = desp.expulsados(e)
    return {"ok": a["ok"] and c["ok"] and c["pods_viejos_borrandose"] == 0 and not ex,
            "evidencia": {"fondo": a, "despliegue": c, "pods": e["pods"], "expulsados": ex,
                          "target": disco.efecto_disco()}}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    sub = ap.add_subparsers(dest="modo", required=True)
    sub.add_parser("estado", help="solo lectura")
    p = sub.add_parser("probar", help="preparar, inyectar, vigilar y retirar (TOCA EL TESTBED)")
    p.add_argument("--limite", type=float, default=PARAMS_POR_DEFECTO["efimero_limite_mi"])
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
    return 0 if disco.probar(sys.modules[__name__], {"efimero_limite_mi": args.limite},
                             args.base, args.duracion, "s25") else 1


if __name__ == "__main__":
    sys.exit(main())
