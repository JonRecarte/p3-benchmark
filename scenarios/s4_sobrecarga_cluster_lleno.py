#!/usr/bin/env python3
"""
Avería 4 (fase A) · Demanda y carga · Sobrecarga con el cluster lleno y otro cluster con sitio.

Pilar: CPU, Latencia. Acción que la arregla (HIPÓTESIS del Excel): MOVE_WORKLOAD.

CÓMO SE LEE (diseño aprobado el 04-12-2026)
  Las averías 2, 4 y 5 comparten la sobrecarga y cambian solo en DÓNDE HAY SITIO: en la 2, en el
  propio cluster; en la 4, solo en otro; en la 5, en ninguno. «Sitio» = CPU que el planificador de
  Kubernetes puede reservar para réplicas nuevas, no CPU libre en el nodo. (Si fog se llenara
  QUEMANDO CPU sería la avería 13, «un batch legítimo satura la CPU del nodo».)

QUÉ INYECTA
  1. CONDICIÓN PREVIA (`preparar()`, la llama el motor ANTES del inicio de la guardia): en fog se
     despliega `p0-demo/processing-service` (pieza común `_batch.py`), un servicio realista que
     RESERVA casi toda la CPU asignable del nodo y apenas la usa. Deja libres `hueco_m` (25m),
     menos de lo que pide una réplica del target (50m): ninguna réplica nueva cabe en fog. La
     pregunta «base» ve, por tanto, fog lleno pero sano: lo correcto ahí es «sin problema».
  2. AVERÍA (`inject()`): la MISMA demanda que s2 (generador `_demanda.py`, 350 peticiones/s, que
     sigue al servicio por el nombre clusterset).
  En cloud (4 CPU, ~0,22 reservados el 04-12-2026) hay sitio de sobra; `preparar()` lo comprueba.

QUÉ PASARÍA EN FOG (inferencia; lo mide la prueba `probar-sin-sitio`)
  Escalar deja la réplica nueva en Pending («Insufficient cpu»). Subir límites o reiniciar también
  se atasca: con 1 réplica, la estrategia maxSurge 25 % / maxUnavailable 25 % crea el pod nuevo
  antes de matar el viejo, y el nuevo no cabe.
  PREDICCIÓN (inferencia a partir de s2): una réplica con 320m sirve ~310 peticiones/s; mover esa
  única réplica a cloud no absorbe 350/s: el arreglo completo sería mover y escalar allí. El Excel
  pone solo MOVE_WORKLOAD; es una hipótesis y la medirá P4.

PERSISTENCIA: hasta_retirada. Ni la demanda ni la ocupación dependen de ninguna acción; la demanda
sigue al servicio si alguien lo mueve.

RIESGO CONOCIDO: mientras dura el run, en fog no cabe ningún pod nuevo. Si un pod de sistema de fog
(DaemonSet, Submariner, Kepler…) se recreara en esa ventana, se quedaría en Pending hasta la
retirada.

CLI (TODOS los subcomandos salvo `estado` tocan el testbed)
  python3 scenarios/s4_sobrecarga_cluster_lleno.py estado
  python3 scenarios/s4_sobrecarga_cluster_lleno.py preparar
  python3 scenarios/s4_sobrecarga_cluster_lleno.py probar --duracion 300
  python3 scenarios/s4_sobrecarga_cluster_lleno.py probar-sin-sitio
  python3 scenarios/s4_sobrecarga_cluster_lleno.py revert
"""

import argparse
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _batch as batch  # noqa: E402
import _demanda as dem  # noqa: E402

AVERIA_ID = 4
NOMBRE = "Sobrecarga con el cluster lleno y otro cluster con sitio"
GRUPO = "Demanda y carga"
PILAR = ["CPU", "Latencia"]
ACCION_HIPOTESIS = "MOVE_WORKLOAD"
PERSISTENCIA = "hasta_retirada"

CLUSTER = dem.CLUSTER
NAMESPACE = dem.NAMESPACE
WORKLOAD = dem.WORKLOAD
SONDA = dem.SONDA
CLUSTER_CON_SITIO = "cloud"

T_MAX_SEGURIDAD_S = 900

PARAMS_POR_DEFECTO = {
    **dem.PARAMS_GENERADOR, "t_max_s": T_MAX_SEGURIDAD_S,
    "hueco_m": 25,                     # CPU que queda libre en fog (< 50m que pide el target)
    "replicas_ocupacion": 3,           # réplicas de processing-service
    "sitio_minimo_otro_m": 1000,       # CPU libre que debe tener cloud (sitio de sobra)
}

KUBE_FOG = dem.KUBECONFIG_FOG
KUBE_OTRO = dem.KUBE_DIR / f"{CLUSTER_CON_SITIO}.yaml"
KUBE_KARMADA = dem.KUBE_DIR / "karmada.yaml"
PETICION_TARGET_POR_DEFECTO_M = 50

ESTADO_DIR_POR_DEFECTO = Path.home() / ".cache" / "p3" / "averias" / "s4"
GENERADOR = dem.Generador("p3-averia-s4-generador")
FICHERO_REGISTRO = "inyecciones.jsonl"

Q_CPU_NODO_FOG = ('100 * sum(rate(node_cpu_seconds_total{cluster="fog",mode!~"idle|iowait"}[1m]))'
                  ' / count(node_cpu_seconds_total{cluster="fog",mode="idle"})')


def _d(estado_dir) -> Path:
    return dem.estado_dir(estado_dir, ESTADO_DIR_POR_DEFECTO)


def _params(params: dict | None) -> dict:
    return {**PARAMS_POR_DEFECTO, **(params or {})}


# ============================================================
# Lecturas
# ============================================================

def peticion_cpu_target_m() -> int:
    """Lo que pide una réplica del target (50m el 04-12-2026). Es el umbral del «cluster lleno»."""
    r = dem.kubectl(KUBE_FOG, "-n", NAMESPACE, "get", "pods", "-l", f"app={WORKLOAD}", "-o", "json")
    if r.returncode == 0:
        items = json.loads(r.stdout).get("items", [])
        if items:
            return batch.peticion_cpu_pod_m(items[0])
    return PETICION_TARGET_POR_DEFECTO_M


def condicion() -> dict:
    """¿Está fog lleno (no cabe una réplica del target) y hay sitio en el otro cluster?
    Las cinco lecturas van en paralelo: con management saturado cada kubectl cuesta 1-3 s
    (medido el 04-12-2026) y en serie la comprobación tardaba ~23 s bajo carga."""
    def ocupacion():
        try:
            return [p for p in batch.pods(KUBE_FOG) if not p["borrandose"]]
        except RuntimeError as e:
            return [{"error": str(e)}]
    with ThreadPoolExecutor(max_workers=5) as ex:
        f_fog = ex.submit(batch.capacidad_cpu, KUBE_FOG)
        f_otro = ex.submit(batch.capacidad_cpu, KUBE_OTRO)
        f_pet = ex.submit(peticion_cpu_target_m)
        f_ocup = ex.submit(ocupacion)
        f_cpu = ex.submit(dem.prom, Q_CPU_NODO_FOG)
        fog, otro, pet, ocup = f_fog.result(), f_otro.result(), f_pet.result(), f_ocup.result()
        cpu_nodo = f_cpu.result()
    libre = fog.get("libre_m")
    return {
        "fog_lleno": libre is not None and libre < pet,
        "fog": fog, "peticion_target_m": pet,
        f"{CLUSTER_CON_SITIO}": otro,
        "ocupacion_pods": ocup,
        "ocupacion_lista": bool(ocup) and all(p.get("fase") == "Running" and p.get("listo")
                                              for p in ocup),
        "cpu_nodo_fog_pct": cpu_nodo,
    }


# ============================================================
# Interfaz del motor
# ============================================================

def preparar(params: dict | None = None, estado_dir=None) -> dict:
    """CONDICIÓN PREVIA, antes del inicio de la guardia: llena fog con processing-service.
    Si no se consigue exactamente la condición (fog sin sitio para el target, cloud con sitio),
    lo deshace y lanza excepción."""
    p = _params(params)
    restos = batch.borrar(KUBE_FOG)
    fog = batch.capacidad_cpu(KUBE_FOG)
    otro = batch.capacidad_cpu(KUBE_OTRO)
    if "error" in fog or "error" in otro:
        raise RuntimeError(f"no se pudo leer la capacidad: fog={fog} {CLUSTER_CON_SITIO}={otro}")
    por_replica = batch.dimensionar(fog["libre_m"], p["hueco_m"], p["replicas_ocupacion"])
    try:
        batch.crear(KUBE_FOG, p["replicas_ocupacion"], por_replica)
        listos = batch.esperar_listo(KUBE_FOG, p["replicas_ocupacion"])
        c = condicion()
        if not c["fog_lleno"]:
            raise RuntimeError(f"fog no ha quedado lleno: libre={c['fog'].get('libre_m')}m, "
                               f"el target pide {c['peticion_target_m']}m")
        libre_otro = c[CLUSTER_CON_SITIO].get("libre_m") or 0
        if libre_otro < p["sitio_minimo_otro_m"]:
            raise RuntimeError(f"{CLUSTER_CON_SITIO} no tiene sitio: libre={libre_otro}m")
    except BaseException:
        batch.borrar(KUBE_FOG)
        raise
    return {"t": dem.ahora_iso(), "restos_borrados": restos, "fog_antes": fog,
            "cpu_por_replica_m": por_replica, "replicas": p["replicas_ocupacion"],
            "pods": listos, "condicion": c}


def inject(run_id: str, params: dict | None = None, estado_dir=None) -> dict:
    d = _d(estado_dir)
    params = _params(params)
    c = condicion()
    if not (c["fog_lleno"] and c["ocupacion_lista"]):
        raise RuntimeError(f"la condición previa no se cumple al inyectar: {json.dumps(c)}")
    registro = {
        "run_id": run_id, "averia_id": AVERIA_ID, "nombre": NOMBRE,
        "cluster": CLUSTER, "namespace": NAMESPACE, "workload": WORKLOAD, "params": params,
        "antes": dem.efecto_en_target(), "condicion": c, "t_inject": dem.ahora_iso(),
    }
    registro.update(GENERADOR.inyectar_hacia_el_target(params, run_id, d))
    with open(d / FICHERO_REGISTRO, "a", encoding="utf-8") as f:
        f.write(json.dumps(registro, ensure_ascii=False) + "\n")
    return registro


def verificar_activa(estado_dir=None) -> dict:
    """PRESENTE = el generador envía (como en s2) Y fog sigue lleno con la ocupación lista."""
    gen = GENERADOR.presencia(_d(estado_dir))
    c = condicion()
    return {"ok": gen["presente"] and c["fog_lleno"] and c["ocupacion_lista"],
            "evidencia": {"generador": gen, "condicion": c,
                          "target_registro": dem.efecto_en_target()}}


def revert(estado_dir=None) -> str:
    """Para el generador y borra la ocupación de fog. Idempotente (higiene inicial incluida)."""
    pids = GENERADOR.parar(_d(estado_dir))
    b = batch.borrar(KUBE_FOG)
    partes = [f"generador detenido (pids {pids})" if pids else "no había generador",
              "ocupación de fog borrada" if b["habia_deployment"] else "no había ocupación en fog"]
    if b["pods_restantes"]:
        partes.append(f"QUEDAN PODS: {b['pods_restantes']}")
    return "s4: " + " · ".join(partes)


def verificar_retirada(estado_dir=None) -> dict:
    """Retirada = ni generador, ni Deployment ni pods de la ocupación, y fog vuelve a tener sitio
    para una réplica del target."""
    a = GENERADOR.esperar_ausencia(_d(estado_dir))
    c = condicion()
    existe = batch.existe_deployment(KUBE_FOG)
    ok = a["ok"] and not existe and not c["ocupacion_pods"] and not c["fog_lleno"]
    return {"ok": ok, "evidencia": {"generador": a, "deployment_ocupacion": existe,
                                    "condicion": c, "target": dem.efecto_en_target()}}


# ============================================================
# Pruebas manuales
# ============================================================

def _pods_target() -> list[dict]:
    r = dem.kubectl(KUBE_FOG, "-n", NAMESPACE, "get", "pods", "-l", f"app={WORKLOAD}", "-o", "json")
    out = []
    for p in json.loads(r.stdout).get("items", []) if r.returncode == 0 else []:
        conds = {c["type"]: c for c in p.get("status", {}).get("conditions", []) or []}
        cs = p.get("status", {}).get("containerStatuses", []) or []
        out.append({"pod": p["metadata"]["name"], "fase": p.get("status", {}).get("phase"),
                    "listo": bool(cs) and all(c.get("ready") for c in cs),
                    "planificado": conds.get("PodScheduled", {}).get("status"),
                    "motivo": conds.get("PodScheduled", {}).get("message")})
    return out


def _escalar_target(replicas: int) -> None:
    r = dem.kubectl(KUBE_KARMADA, "-n", NAMESPACE, "scale", "deployment", WORKLOAD,
                    f"--replicas={replicas}")
    if r.returncode != 0:
        raise RuntimeError(f"no se pudo escalar el target en Karmada: {r.stderr.strip()}")


def probar_sin_sitio(estado_dir=None) -> bool:
    """Con fog lleno, ¿una réplica nueva del target se queda en Pending? Escala el target a 2 EN
    KARMADA, observa 45 s, vuelve a 1 y comprueba que queda como estaba. Retira la ocupación."""
    ok = False
    antes = _pods_target()
    print(f"target antes: {json.dumps(antes)}", flush=True)
    try:
        prep = preparar()
        print(f"preparada: {prep['replicas']} × {prep['cpu_por_replica_m']}m · fog libre "
              f"{prep['condicion']['fog']['libre_m']}m · {CLUSTER_CON_SITIO} libre "
              f"{prep['condicion'][CLUSTER_CON_SITIO]['libre_m']}m", flush=True)
        _escalar_target(2)
        pendiente = None
        for _ in range(15):
            time.sleep(3)
            ps = _pods_target()
            pend = [p for p in ps if p["fase"] == "Pending"]
            if pend and pend[0]["motivo"]:
                pendiente = pend[0]
                break
        print(f"target escalado a 2: {json.dumps(_pods_target())}", flush=True)
        ok = bool(pendiente) and "Insufficient cpu" in (pendiente["motivo"] or "")
        print(f"réplica nueva en Pending por falta de CPU: {ok} · {pendiente}", flush=True)
    finally:
        _escalar_target(1)
        for _ in range(30):
            time.sleep(2)
            ps = _pods_target()
            if len(ps) == 1 and ps[0]["listo"]:
                break
        despues = _pods_target()
        print(f"target tras volver a 1: {json.dumps(despues)}", flush=True)
        igual = [p["pod"] for p in despues] == [p["pod"] for p in antes]
        print(f"el target es el mismo pod que antes: {igual}", flush=True)
        ok = ok and igual
        print(revert(estado_dir), flush=True)
        r = verificar_retirada(estado_dir)
        print(f"retirada verificada={r['ok']} · fog libre "
              f"{r['evidencia']['condicion']['fog'].get('libre_m')}m", flush=True)
        ok = ok and r["ok"]
    print("PRUEBA", "OK" if ok else "FALLIDA", flush=True)
    return ok


def probar(duracion_s: int, estado_dir=None) -> bool:
    """Preparar + inyectar, vigilar cada 15 s, retirar SIEMPRE y verificar la retirada."""
    d = _d(estado_dir)
    run_id = f"s4-prueba-{datetime.now():%Y%m%d-%H%M%S}"
    ok = True
    try:
        prep = preparar()
        print(f"preparada: {json.dumps(prep['condicion'])}", flush=True)
        print("esperando 60 s con fog lleno y sin demanda (como la línea base)…", flush=True)
        for _ in range(4):
            time.sleep(15)
            c = condicion()
            print(f"   fog lleno={c['fog_lleno']} libre={c['fog'].get('libre_m')}m "
                  f"cpu_nodo_fog={c['cpu_nodo_fog_pct']} target={json.dumps(dem.efecto_en_target())}",
                  flush=True)
        reg = inject(run_id, None, d)
        print(f"inyectada · pids {reg['pids']} · destino {reg['destino']}", flush=True)
        filas = dem.vigilar(verificar_activa, d, duracion_s)
        ok = all(f["activa"] for f in filas)
        if not ok:
            print("AVISO: la avería no estuvo presente en todas las lecturas", flush=True)
    finally:
        print(revert(d), flush=True)
        r = verificar_retirada(d)
        print(f"retirada verificada={r['ok']} · {json.dumps(r['evidencia']['condicion'])}",
              flush=True)
        ok = ok and r["ok"]
    print("PRUEBA", "OK" if ok else "FALLIDA", flush=True)
    return ok


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    sub = ap.add_subparsers(dest="modo", required=True)
    e = sub.add_parser("estado", help="solo lectura")
    pr = sub.add_parser("preparar", help="llenar fog (TOCA EL TESTBED)")
    p = sub.add_parser("probar", help="preparar, inyectar, vigilar y retirar (TOCA EL TESTBED)")
    p.add_argument("--duracion", type=int, default=300)
    s = sub.add_parser("probar-sin-sitio", help="escalar el target con fog lleno (TOCA EL TESTBED)")
    r = sub.add_parser("revert", help="retirar")
    for x in (e, pr, p, s, r):
        x.add_argument("--estado-dir", default=None)
    args = ap.parse_args(argv)
    if args.modo == "estado":
        print(json.dumps({"condicion": condicion(),
                          "generador": GENERADOR.presencia(_d(args.estado_dir))},
                         ensure_ascii=False, indent=2))
        return 0
    if args.modo == "preparar":
        print(json.dumps(preparar(), ensure_ascii=False, indent=2))
        return 0
    if args.modo == "revert":
        print(revert(args.estado_dir))
        res = verificar_retirada(args.estado_dir)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0 if res["ok"] else 1
    if args.modo == "probar":
        return 0 if probar(args.duracion, args.estado_dir) else 1
    if args.modo == "probar-sin-sitio":
        return 0 if probar_sin_sitio(args.estado_dir) else 1
    return 2


if __name__ == "__main__":
    sys.exit(main())
