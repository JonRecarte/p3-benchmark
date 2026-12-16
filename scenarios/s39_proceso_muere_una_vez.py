#!/usr/bin/env python3
"""
Avería 39 (fase A) · Proceso bloqueado o caído · El proceso muere una vez.

Pilar: QoS. Acción que la arregla (HIPÓTESIS del Excel): WAIT_NATIVE. Fuentes: Ghosh22; Yan25;
P1 (S1).

QUÉ INYECTA (diseño aprobado por el autor el 09-12-2026, decisiones W6 y W7; CLAUDE.md §7.1)
  1. CONDICIÓN PREVIA (`preparar()`, antes de la guardia): la DEMANDA DE FONDO (W7).
  2. AVERÍA: UNA violación de segmento (SIGSEGV) en el proceso principal del target, una sola vez
     (W6). Kubernetes reinicia el contenedor (restartPolicy Always) y la aplicación vuelve sola: el
     arreglo es esperar. Queda como rastro el reinicio (último fin «Error», código 139); no hay
     traza en el log de la aplicación (Python no instala manejador de SIGSEGV).
  CÓMO (desviación de detalle, medida; `_proceso.py`): `kill -SEGV` desde el host NO sirve: el
  proceso es el PID 1 de su contenedor y el kernel descarta desde fuera las señales sin manejador
  (medido en local el 09-12-2026: el contenedor siguió vivo). Se provoca un fallo de verdad: desde
  el host de fog, como root, ptrace pone el contador de programa del proceso en 0 y lo suelta; la
  instrucción siguiente falla y el kernel le manda el SIGSEGV él mismo. Medido en local: salida 139.
  `inject()` espera a que el pod cuente el reinicio (máx. 90 s) y lo registra con su código.

PERSISTENCIA: transitoria de duración 0 (`duracion_s()` = 0): pasa dentro de `inject()`; en los
tres instantes (t030, t120, t300) el motor exige «retirada», es decir, el target ya vuelto.
`revert()` para la demanda y espera a que el target esté entero (`_despliegue.restaurar()`
espera hasta 240 s a que el pod esté listo); no recrea el pod (el contador de
reinicios queda subido, como el rastro de otras averías).

PRESENTE = algún pod vivo del target no está listo (aún no ha vuelto) Y la demanda de fondo envía.
Como registro: reinicios, último fin y código del contenedor, y el efecto en el target.

CLI (todos los subcomandos salvo `estado` tocan el testbed)
  python3 scenarios/s39_proceso_muere_una_vez.py estado
  python3 scenarios/s39_proceso_muere_una_vez.py probar --base 60 --observar 180
  python3 scenarios/s39_proceso_muere_una_vez.py revert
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

AVERIA_ID = 39
NOMBRE = "El proceso muere una vez"
GRUPO = "Proceso bloqueado o caído"
PILAR = ["QoS"]
ACCION_HIPOTESIS = "WAIT_NATIVE"
PERSISTENCIA = "transitoria"

CLUSTER = dem.CLUSTER
NAMESPACE = dem.NAMESPACE
WORKLOAD = dem.WORKLOAD
SONDA = dem.SONDA

T_MAX_SEGURIDAD_S = 900
T_REINICIO_S = 90                                     # inject(): hasta ver el reinicio

PARAMS_POR_DEFECTO = {
    "fondo_rps": dem.PARAMS_FONDO["tasa_rps"],        # 100/s desde el 10-12-2026 (M1)
}

ESTADO_DIR_POR_DEFECTO = ram.estado_dir_por_defecto("s39")
FICHERO_REGISTRO = "inyecciones.jsonl"


def _d(estado_dir) -> Path:
    return dem.estado_dir(estado_dir, ESTADO_DIR_POR_DEFECTO)


def _params(params: dict | None) -> dict:
    return {**PARAMS_POR_DEFECTO, **(params or {})}


def duracion_s(params: dict | None = None) -> float:
    """Contrato «transitoria»: la caída ocurre (y Kubernetes la atiende) dentro de `inject()`."""
    return 0.0


def _resumen_pods(pods: list[dict]) -> list[dict]:
    return [{k: p.get(k) for k in ("pod", "fase", "listo", "reinicios", "ultimo_fin",
                                   "ultimo_codigo", "ultimo_fin_t", "esperando")} for p in pods]


# ============================================================
# Interfaz del motor
# ============================================================

def preparar(params: dict | None = None, estado_dir=None) -> dict:
    """CONDICIÓN PREVIA, antes de la guardia: lanza la demanda de fondo."""
    return {"t": dem.ahora_iso(), "antes": dem.efecto_en_target(),
            "fondo": ram.lanzar_fondo("s39", _params(params))}


def inject(run_id: str, params: dict | None = None, estado_dir=None) -> dict:
    d = _d(estado_dir)
    p = _params(params)
    fondo = ram.exigir_fondo()
    if not desp.en_canonico(desp.estado())["ok"]:
        raise RuntimeError("el target no está en su estado canónico antes de inyectar")
    vivos = proc.pods_vivos()
    if len(vivos) != 1:
        raise RuntimeError(f"se esperaba 1 pod vivo del target y hay {len(vivos)}")
    pod = vivos[0]
    procs = proc.procesos(vivos)
    principal = [x for x in procs[0].get("procesos", []) if x.get("pid_ns") == 1]
    if not procs[0].get("ok") or len(principal) != 1:
        raise RuntimeError(f"no se encontró el proceso principal del target en fog: {json.dumps(procs)[:400]}")
    ctl.guardar_params(d, p)
    registro = {
        "run_id": run_id, "averia_id": AVERIA_ID, "nombre": NOMBRE,
        "cluster": CLUSTER, "namespace": NAMESPACE, "workload": WORKLOAD, "params": p,
        "antes": dem.efecto_en_target(), "fondo": ram.fondo_resumen(fondo),
        "pod_antes": _resumen_pods([pod])[0], "pid": principal[0]["pid"], "t_inject": dem.ahora_iso(),
    }
    s = proc.segv(principal[0]["pid"])
    registro["segv"] = s
    registro["t_segv"] = dem.ahora_iso()
    r = proc.esperar_reinicio(pod["pod"], pod.get("reinicios") or 0, max_s=T_REINICIO_S) \
        if s["codigo"] == 0 else {"ok": False, "motivo": "segv falló"}
    registro["reinicio"] = r
    with open(d / FICHERO_REGISTRO, "a", encoding="utf-8") as f:
        f.write(json.dumps(registro, ensure_ascii=False) + "\n")
    if s["codigo"] != 0 or not r["ok"]:
        raise RuntimeError(f"el target no murió y volvió a arrancar: {json.dumps(s)} · {json.dumps(r)}")
    return registro


def verificar_activa(estado_dir=None) -> dict:
    pods = proc.pods_vivos()
    caido = not pods or not all(p.get("listo") for p in pods)
    fondo = dem.FONDO.presencia()
    return {"ok": caido and fondo["presente"],
            "evidencia": {"pods": _resumen_pods(pods), "fondo": ram.fondo_resumen(fondo),
                          "target_registro": dem.efecto_en_target()}}


def revert(estado_dir=None) -> str:
    """Para la demanda de fondo y espera a que el target esté entero (canónico y listo); si la
    configuración no fuera la canónica, la devuelve. No recrea el pod. Idempotente."""
    if estado_dir is not None:
        dem.FONDO.copiar_registro(_d(estado_dir))
    r = None
    try:
        pids = dem.FONDO.parar()
    finally:
        r = desp.restaurar()                 # si el pod aún no está listo, espera (máx. 240 s)
    partes = [f"demanda de fondo detenida (pids {pids})" if pids else "no había demanda de fondo",
              f"target devuelto al estado canónico en {r.get('tardo_s')} s" if r.get("cambio")
              else ("target entero" if r.get("ok") else "")]
    if not r.get("ok"):
        partes.append(f"TARGET NO ENTERO: {json.dumps(r.get('coincide'))[:300]}")
    return "s39: " + " · ".join(x for x in partes if x)


def verificar_retirada(estado_dir=None) -> dict:
    """Retirada = sin demanda de fondo y el target canónico, con todos sus pods listos."""
    a = dem.FONDO.esperar_ausencia()
    e = desp.estado()
    c = desp.en_canonico(e)
    return {"ok": a["ok"] and c["ok"] and c["pods_viejos_borrandose"] == 0,
            "evidencia": {"fondo": a, "despliegue": c, "pods": e["pods"],
                          "target": dem.efecto_en_target()}}


# ============================================================
# Prueba (TOCA EL TESTBED)
# ============================================================

def probar(base_s: int, observar_s: int, cada_s: int = 5) -> bool:
    """preparar → base → inject → lecturas cada `cada_s` (lo esperado: retirada desde +5 s) →
    revert (siempre)."""
    import signal

    def cortar(signum, frame):
        raise ram.Interrumpida(f"señal {signum}")

    for s in (signal.SIGTERM, signal.SIGINT):
        signal.signal(s, cortar)
    d = _d(None)
    run_id = f"s39-prueba-{time.strftime('%Y%m%d-%H%M%S')}"
    ok = True
    try:
        print(f"preparada: {json.dumps(preparar().get('fondo'), default=str)[:400]}", flush=True)
        time.sleep(base_s)
        t_ini = time.monotonic()
        reg = inject(run_id, None, d)
        print(f"inyectada en {time.monotonic() - t_ini:.1f} s: segv {reg.get('segv')} · "
              f"reinicio {json.dumps(reg.get('reinicio'), default=str)}", flush=True)
        t0 = time.monotonic()
        while time.monotonic() - t0 < observar_s:
            time.sleep(cada_s)
            t = time.monotonic() - t0
            v = verificar_activa(d)
            esperada = False if t > 5 else None
            ev = v["evidencia"]
            tr = ev["target_registro"]
            fila = {"t_s": round(t), "activa": v["ok"], "esperada": esperada, "pods": ev["pods"],
                    "fondo_ok_por_s": ev["fondo"].get("ok_por_s"),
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
    p = sub.add_parser("probar", help="provocar la caída y observar (TOCA EL TESTBED)")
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
    return 0 if probar(args.base, args.observar) else 1


if __name__ == "__main__":
    sys.exit(main())
