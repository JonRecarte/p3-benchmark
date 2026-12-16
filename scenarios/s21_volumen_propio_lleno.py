#!/usr/bin/env python3
"""
Avería 21 (fase A) · Disco · El volumen propio de la aplicación se llena.

Pilar: Disco. Acción que la arregla (HIPÓTESIS del Excel): MOVE_WORKLOAD (a medir). Fuentes:
Gunawi16, Yan25. Requisito del Excel: «Volumen propio de la app, nunca el disco de Prometheus».

QUÉ INYECTA (diseño aprobado por el autor el 08-12-2026; CLAUDE.md §7.1)
  1. CONDICIÓN PREVIA (`preparar()`, antes de la guardia): la DEMANDA DE FONDO (`_disco`).
  2. AVERÍA: el volumen propio del target (256 MiB, `/data`; manifests/target-data/) se llena
     con COPIAS LOCALES del registro de eventos que nadie purga: ficheros
     `/data/snapshots/events-snapshot-<día>.tar` de días anteriores, reservados con
     `posix_fallocate` (sin escribir datos: instantáneo y casi sin E/S) hasta dejar `libre_mb`
     libres. El motor lo hace dentro del pod (`kubectl exec`); las herramientas no pueden. La
     retención del registro no toca `snapshots/`, así que el volumen sigue lleno: el registro
     falla con `ENOSPC` y el target responde 500 a todo `POST /data` (usuarios y clients).
     `/health` y `/ready` no miran el disco (D5): la sonda no lo ve.
     Ningún pod nuevo ni proceso delata la avería; se ve en el volumen (node-exporter), en los
     logs del target (`journal write failed … No space left on device`) y en los clients.

PERSISTENCIA: hasta_retirada. `revert()` para la demanda y borra `/data/snapshots`.

PRESENTE = el volumen tiene menos de `UMBRAL_LLENO_MI` libres, `/data/snapshots` ocupa algo
(lo leído en `/admin/journal` de un pod del target) Y la demanda de fondo envía.

CLI (todos los subcomandos salvo `estado` tocan el testbed)
  python3 scenarios/s21_volumen_propio_lleno.py estado
  python3 scenarios/s21_volumen_propio_lleno.py probar --base 60 --duracion 300
  python3 scenarios/s21_volumen_propio_lleno.py revert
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

AVERIA_ID = 21
NOMBRE = "El volumen propio de la aplicación se llena"
GRUPO = "Disco"
PILAR = ["Disco"]
ACCION_HIPOTESIS = "MOVE_WORKLOAD"
PERSISTENCIA = "hasta_retirada"

CLUSTER = disco.CLUSTER
NAMESPACE = disco.NAMESPACE
WORKLOAD = disco.WORKLOAD
SONDA = dem.SONDA

T_MAX_SEGURIDAD_S = 900

DIR_SNAPSHOTS = f"{disco.DATA_DIR}/snapshots"
UMBRAL_LLENO_MI = 1.0          # «lleno» = menos de esto libre (el registro escribe ~230 B por evento)
LIBRE_RETIRADA_MI = 64         # retirada: el registro ocupa como mucho ~100 MiB de 256

PARAMS_POR_DEFECTO = {
    "libre_mb": 0,                                    # R11 (08-12-2026): lleno al instante
    "fondo_rps": dem.PARAMS_FONDO["tasa_rps"],        # 100/s desde el 10-12-2026 (M1)
}

ESTADO_DIR_POR_DEFECTO = disco.estado_dir_por_defecto("s21")
FICHERO_REGISTRO = "inyecciones.jsonl"

# Dentro del pod: reserva ficheros de hasta 32 MiB con fecha de días anteriores hasta dejar
# `libre` bytes; si `posix_fallocate` no cabe (metadatos), prueba con la mitad.
CODIGO_LLENAR = """import datetime, json, os
d = "{dir}"; libre = {libre}; os.makedirs(d, exist_ok=True)
hoy = datetime.date.today(); n = 0; total = 0; i = 1; trozo = 32 << 20
while True:
    st = os.statvfs("{data}"); disp = st.f_bavail * st.f_frsize - libre
    if disp < 4096 or i > 400:
        break
    dia = hoy - datetime.timedelta(days=i)
    p = os.path.join(d, "events-snapshot-%s.tar" % dia.strftime("%Y%m%d"))
    tam = min(trozo, disp)
    while tam >= 4096:
        fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o644)
        try:
            os.posix_fallocate(fd, 0, tam)
            break
        except OSError:
            os.ftruncate(fd, 0); tam //= 2
        finally:
            os.close(fd)
    if tam < 4096:
        os.unlink(p); break
    t = (datetime.datetime.combine(dia, datetime.time(2, 15)) - datetime.datetime(1970, 1, 1)).total_seconds()
    os.utime(p, (t, t)); n += 1; total += tam; i += 1
st = os.statvfs("{data}")
print(json.dumps({{"ficheros": n, "reservado_mi": round(total / 1048576, 1),
                  "libre_mi": round(st.f_bavail * st.f_frsize / 1048576, 2)}}))
"""

CODIGO_VACIAR = """import json, os, shutil
d = "{dir}"; hab = os.path.isdir(d); shutil.rmtree(d, ignore_errors=True)
st = os.statvfs("{data}")
print(json.dumps({{"habia": hab, "queda": os.path.exists(d),
                  "libre_mi": round(st.f_bavail * st.f_frsize / 1048576, 2)}}))
"""


def _d(estado_dir) -> Path:
    return dem.estado_dir(estado_dir, ESTADO_DIR_POR_DEFECTO)


def _params(params: dict | None) -> dict:
    return {**PARAMS_POR_DEFECTO, **(params or {})}


def llenar(p: dict) -> dict:
    return disco.exec_target(CODIGO_LLENAR.format(dir=DIR_SNAPSHOTS, data=disco.DATA_DIR,
                                                  libre=int(float(p["libre_mb"]) * 2**20)))


def vaciar() -> dict:
    return disco.exec_target(CODIGO_VACIAR.format(dir=DIR_SNAPSHOTS, data=disco.DATA_DIR))


def lleno(j: list[dict]) -> bool:
    """Algún pod del target ve el volumen con menos de UMBRAL_LLENO_MI libres y snapshots dentro."""
    return any(x.get("volumen_libre_mi") is not None and x["volumen_libre_mi"] < UMBRAL_LLENO_MI
               and (x.get("dirs_mi") or {}).get("snapshots", 0) > 0 for x in j)


def sin_snapshots(j: list[dict]) -> bool:
    """Todos los pods leídos sin error y ninguno ve `snapshots` en el volumen."""
    return bool(j) and all("error" not in x and "snapshots" not in (x.get("dirs_mi") or {})
                           for x in j)


# ============================================================
# Interfaz del motor
# ============================================================

def preparar(params: dict | None = None, estado_dir=None) -> dict:
    """CONDICIÓN PREVIA, antes de la guardia: lanza la demanda de fondo."""
    return disco.preparar_fondo("s21", _params(params))


def inject(run_id: str, params: dict | None = None, estado_dir=None) -> dict:
    d = _d(estado_dir)
    p = _params(params)
    fondo = ram.exigir_fondo()
    if not desp.en_canonico(desp.estado())["ok"]:
        raise RuntimeError("el target no está en su estado canónico antes de inyectar")
    antes = disco.journal_target()
    if not sin_snapshots(antes):
        raise RuntimeError(f"no se puede inyectar: ya hay snapshots o no se lee el volumen: "
                           f"{json.dumps(antes)}")
    ctl.guardar_params(d, p)
    registro = {
        "run_id": run_id, "averia_id": AVERIA_ID, "nombre": NOMBRE,
        "cluster": CLUSTER, "namespace": NAMESPACE, "workload": WORKLOAD, "params": p,
        "antes": disco.efecto_disco(), "volumen_antes": antes,
        "fondo": ram.fondo_resumen(fondo), "t_inject": dem.ahora_iso(),
        "relleno": llenar(p),
    }
    time.sleep(3)
    registro["volumen"] = disco.journal_target()
    with open(d / FICHERO_REGISTRO, "a", encoding="utf-8") as f:
        f.write(json.dumps(registro, ensure_ascii=False) + "\n")
    if not lleno(registro["volumen"]):
        raise RuntimeError(f"el volumen no quedó lleno: {json.dumps(registro['volumen'])}")
    return registro


def verificar_activa(estado_dir=None) -> dict:
    j = disco.journal_target()
    fondo = dem.FONDO.presencia()
    return {"ok": lleno(j) and fondo["presente"],
            "evidencia": {"volumen": j, "fondo": ram.fondo_resumen(fondo),
                          "disco": disco.metricas_disco(),
                          "target_registro": dem.efecto_en_target()}}


def revert(estado_dir=None) -> str:
    """Para la demanda de fondo y borra las copias del volumen. Idempotente."""
    if estado_dir is not None:
        dem.FONDO.copiar_registro(_d(estado_dir))
    try:
        pids = dem.FONDO.parar()
    finally:
        try:
            v = vaciar()
            vac = (f"snapshots borrados (libre {v.get('libre_mi')} MiB)" if v.get("habia")
                   else f"no había snapshots (libre {v.get('libre_mi')} MiB)")
            if v.get("queda"):
                vac = f"QUEDAN SNAPSHOTS en {DIR_SNAPSHOTS}"
        except RuntimeError as e:
            vac = f"NO SE PUDO VACIAR EL VOLUMEN: {e}"
    return "s21: " + " · ".join([
        f"demanda de fondo detenida (pids {pids})" if pids else "no había demanda de fondo", vac])


def con_sitio(j: list[dict]) -> bool:
    return bool(j) and all((x.get("volumen_libre_mi") or 0) >= LIBRE_RETIRADA_MI for x in j)


def verificar_retirada(estado_dir=None) -> dict:
    """Retirada = sin demanda de fondo, ningún pod del target ve `snapshots` en el volumen y el
    volumen tiene al menos LIBRE_RETIRADA_MI libres. Que el registro vuelva a escribir depende del
    tráfico (lo limpia la siguiente escritura correcta, p. ej. un evento de un client): queda como
    evidencia, no se exige."""
    a = dem.FONDO.esperar_ausencia()
    j = disco.journal_target()
    return {"ok": a["ok"] and sin_snapshots(j) and con_sitio(j),
            "evidencia": {"fondo": a, "volumen": j, "target": disco.efecto_disco()}}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    sub = ap.add_subparsers(dest="modo", required=True)
    sub.add_parser("estado", help="solo lectura")
    p = sub.add_parser("probar", help="preparar, inyectar, vigilar y retirar (TOCA EL TESTBED)")
    p.add_argument("--libre", type=float, default=PARAMS_POR_DEFECTO["libre_mb"])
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
    return 0 if disco.probar(sys.modules[__name__], {"libre_mb": args.libre}, args.base,
                             args.duracion, "s21") else 1


if __name__ == "__main__":
    sys.exit(main())
