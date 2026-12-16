#!/usr/bin/env python3
"""
Avería 34 (fase A) · Proceso bloqueado o caído · Workers bloqueados (fallo gris).

Pilar: QoS. Acción que la arregla (HIPÓTESIS del Excel): RESTART_WORKLOAD. Fuentes: Lou20; Liu19;
HuangGray17.

QUÉ INYECTA (diseño aprobado por el autor el 09-12-2026, decisiones W2, W3, W4 y W7; CLAUDE.md §7.1)
  1. CONDICIÓN PREVIA (`preparar()`, antes de la guardia): la DEMANDA DE FONDO (W7).
  2. AVERÍA: el target canónico (0.4.0 o posterior, W3) retiene la ADMISIÓN de `POST /data` por su mando en
     caliente (`/admin/workers`, ámbito `data`, W2): cada `POST /data` espera un worker que no
     llega y, a los 30 s, recibe 503 (los clientes, con 2 s de timeout, ya se fueron). `/health`
     y `/ready` van bien: la sonda no ve nada (fallo gris). Nada en el log de la aplicación y nada
     cambia en Kubernetes: ni versión, ni configuración, ni reinicios.
  El estado vive en el proceso: un reinicio del target lo cura (la acción hipótesis). Mientras no
  se reinicie, sigue (hasta la retirada o el `ttl_s` de seguridad).
  W4: 35 y 36 son esta misma avería física; su diferencia (qué hay en los datos) se aplica en el
  modo controlado. En el modo libre no se lanzan.
  MEDIDO EN LOCAL (09-12-2026, Docker con 0,32 CPU y 80 MiB, 64 hilos con 2 s de timeout ≈ 32
  peticiones/s): todos los `POST /data` en timeout, `/health` 200 en 7 ms, ~900 peticiones
  esperando a la vez y la memoria de 40 a 61 MiB; al soltar, 485/485 bien.

PERSISTENCIA: hasta_retirada. `revert()` para la demanda y suelta la admisión.

PRESENTE = TODOS los pods del target retienen el ámbito `data` (`/admin/workers`, solo el motor)
Y la demanda de fondo envía. Como registro: las métricas de los clients y el efecto en el target.

CLI (todos los subcomandos salvo `estado` tocan el testbed)
  python3 scenarios/s34_workers_bloqueados.py estado
  python3 scenarios/s34_workers_bloqueados.py probar --base 60 --duracion 300
  python3 scenarios/s34_workers_bloqueados.py revert
"""

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _control as ctl  # noqa: E402
import _demanda as dem  # noqa: E402
import _despliegue as desp  # noqa: E402
import _proceso as proc  # noqa: E402
import _ram as ram  # noqa: E402

AVERIA_ID = 34
NOMBRE = "Workers bloqueados (fallo gris)"
GRUPO = "Proceso bloqueado o caído"
PILAR = ["QoS"]
ACCION_HIPOTESIS = "RESTART_WORKLOAD"
PERSISTENCIA = "hasta_retirada"

CLUSTER = dem.CLUSTER
NAMESPACE = dem.NAMESPACE
WORKLOAD = dem.WORKLOAD
SONDA = dem.SONDA

T_MAX_SEGURIDAD_S = 900
SCOPE = "data"

PARAMS_POR_DEFECTO = {
    "scope": SCOPE,
    "ttl_s": T_MAX_SEGURIDAD_S,                       # se suelta sola aunque el motor muera
    "fondo_rps": dem.PARAMS_FONDO["tasa_rps"],        # 100/s desde el 10-12-2026 (M1)
}

ESTADO_DIR_POR_DEFECTO = ram.estado_dir_por_defecto("s34")
FICHERO_REGISTRO = "inyecciones.jsonl"


def _d(estado_dir) -> Path:
    return dem.estado_dir(estado_dir, ESTADO_DIR_POR_DEFECTO)


def _params(params: dict | None) -> dict:
    return {**PARAMS_POR_DEFECTO, **(params or {})}


# ============================================================
# Interfaz del motor (común a 34 y 37: solo cambia el ámbito)
# ============================================================

def preparar_con(clave: str, params: dict) -> dict:
    return {"t": dem.ahora_iso(), "antes": dem.efecto_en_target(),
            "fondo": ram.lanzar_fondo(clave, params)}


def inject_con(info: dict, run_id: str, p: dict, d: Path) -> dict:
    """`info`: averia_id, nombre y fichero de registro del módulo que inyecta (el motor carga cada
    módulo con `spec_from_file_location`, sin registrarlo en `sys.modules`)."""
    fondo = ram.exigir_fondo()
    if not desp.en_canonico(desp.estado())["ok"]:
        raise RuntimeError("el target no está en su estado canónico antes de inyectar")
    previa = proc.suelta(proc.admision())
    if not previa["ok"]:
        raise RuntimeError(f"la admisión del target no está libre antes de inyectar: {previa}")
    ctl.guardar_params(d, p)
    registro = {
        "run_id": run_id, "averia_id": info["averia_id"], "nombre": info["nombre"],
        "cluster": CLUSTER, "namespace": NAMESPACE, "workload": WORKLOAD, "params": p,
        "antes": dem.efecto_en_target(), "clients_antes": ctl.metricas_clients(),
        "fondo": ram.fondo_resumen(fondo), "t_inject": dem.ahora_iso(),
    }
    r = proc.retener(p["scope"], p["ttl_s"])
    registro["admision"] = r
    with open(d / info["fichero"], "a", encoding="utf-8") as f:
        f.write(json.dumps(registro, ensure_ascii=False) + "\n")
    if not r["ok"]:
        raise RuntimeError(f"el target no retuvo la admisión ({p['scope']}): {json.dumps(r)[:400]}")
    return registro


def verificar_activa_con(p: dict) -> dict:
    est = proc.admision()
    ret = proc.retenida(est, p["scope"])
    fondo = dem.FONDO.presencia()
    return {"ok": ret["ok"] and fondo["presente"],
            "evidencia": {"admision": est, "retenida": ret, "fondo": ram.fondo_resumen(fondo),
                          "clients": ctl.metricas_clients(), "target_registro": dem.efecto_en_target()}}


def revert_con(clave: str, d: Path | None) -> str:
    """Para la demanda de fondo, suelta la admisión y deja el target canónico. Idempotente."""
    if d is not None:
        dem.FONDO.copiar_registro(d)
    s = r = None
    try:
        pids = dem.FONDO.parar()
    finally:
        try:
            s = proc.soltar()
        finally:
            r = desp.restaurar()
    partes = [f"demanda de fondo detenida (pids {pids})" if pids else "no había demanda de fondo",
              "admisión suelta" if s and s["ok"] else f"ADMISIÓN NO SOLTADA: {json.dumps(s)[:300]}",
              f"target devuelto al estado canónico en {r.get('tardo_s')} s" if r.get("cambio")
              else ("target ya canónico" if r.get("ok") else "")]
    if not r.get("ok"):
        partes.append(f"TARGET NO RESTAURADO: {json.dumps(r.get('coincide'))}")
    return f"{clave}: " + " · ".join(x for x in partes if x)


def verificar_retirada_con() -> dict:
    """Retirada = sin demanda de fondo, ningún pod retiene nada y el target canónico."""
    a = dem.FONDO.esperar_ausencia()
    est = proc.admision()
    libre = proc.suelta(est)
    e = desp.estado()
    c = desp.en_canonico(e)
    return {"ok": a["ok"] and libre["ok"] and c["ok"] and c["pods_viejos_borrandose"] == 0,
            "evidencia": {"fondo": a, "admision": est, "libre": libre, "despliegue": c,
                          "pods": e["pods"], "target": dem.efecto_en_target()}}


def preparar(params: dict | None = None, estado_dir=None) -> dict:
    """CONDICIÓN PREVIA, antes de la guardia: lanza la demanda de fondo."""
    return preparar_con("s34", _params(params))


def inject(run_id: str, params: dict | None = None, estado_dir=None) -> dict:
    return inject_con({"averia_id": AVERIA_ID, "nombre": NOMBRE, "fichero": FICHERO_REGISTRO},
                      run_id, _params(params), _d(estado_dir))


def verificar_activa(estado_dir=None) -> dict:
    return verificar_activa_con(ctl.leer_params(_d(estado_dir), PARAMS_POR_DEFECTO))


def revert(estado_dir=None) -> str:
    return revert_con("s34", _d(estado_dir) if estado_dir is not None else None)


def verificar_retirada(estado_dir=None) -> dict:
    return verificar_retirada_con()


def main_con(mod, argv=None) -> int:
    ap = argparse.ArgumentParser(description=mod.__doc__.split("\n")[1])
    sub = ap.add_subparsers(dest="modo", required=True)
    sub.add_parser("estado", help="solo lectura")
    p = sub.add_parser("probar", help="preparar, inyectar, vigilar y retirar (TOCA EL TESTBED)")
    p.add_argument("--base", type=int, default=60)
    p.add_argument("--duracion", type=int, default=300)
    sub.add_parser("revert", help="retirar (TOCA EL TESTBED)")
    args = ap.parse_args(argv)
    clave = f"s{mod.AVERIA_ID}"
    if args.modo == "estado":
        print(json.dumps({"activa": mod.verificar_activa(), "retirada": mod.verificar_retirada()},
                         ensure_ascii=False, indent=2, default=str))
        return 0
    if args.modo == "revert":
        print(mod.revert())
        res = mod.verificar_retirada()
        print(json.dumps(res, ensure_ascii=False, indent=2, default=str))
        return 0 if res["ok"] else 1
    return 0 if ram.probar(mod, None, args.base, args.duracion, clave) else 1


if __name__ == "__main__":
    sys.exit(main_con(sys.modules[__name__]))
