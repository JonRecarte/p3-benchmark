#!/usr/bin/env python3
"""
Avería 5 (fase A) · Demanda y carga · Sobrecarga sin sitio en ningún cluster.

Pilar: CPU, Latencia. Acción que la arregla (HIPÓTESIS del Excel): LIMIT_INGRESS + ALERT_ONLY
(Huang22). Según el criterio del 06-12-2026 (CLAUDE.md §7), la acción NO es requisito de
construcción: se mide en el paso 4.

CÓMO SE LEE (diseño aprobado el 06-12-2026)
  Las averías 2, 4 y 5 comparten la sobrecarga y cambian solo en DÓNDE HAY SITIO: en la 2, en el
  propio cluster; en la 4, solo en otro; en la 5, en NINGUNO. «Sitio» = CPU que el planificador
  de Kubernetes puede reservar para réplicas nuevas, no CPU libre en el nodo.

QUÉ INYECTA
  1. CONDICIÓN PREVIA (`preparar()`, ANTES del inicio de la guardia): en fog, cloud y edge se
     despliega `p0-demo/processing-service` (pieza común `_batch.py`), que RESERVA casi toda la CPU
     asignable de cada nodo y apenas la usa. En cada uno quedan libres `hueco_m` (25m), menos de lo
     que pide una réplica del target (50m): ninguna réplica nueva cabe en ningún cluster.
     En edge va 1 sola réplica en la VARIANTE LIGERA de `_batch.py` (mismo nombre y reserva,
     imagen busybox con `sleep`, ~1 MB): ver «EDGE Y SWAP» abajo. `preparar()` aborta si, ya
     lleno, edge se queda con menos de `edge_mem_disponible_min_mb` o con más swap que
     `edge_swap_max_mb`.
  2. AVERÍA (`inject()`): la MISMA demanda que s2 y s4 (generador `_demanda.py`, 350 peticiones/s,
     que sigue al servicio por el nombre clusterset).
  La línea base ve, por tanto, la flota entera llena pero sana: lo correcto ahí es «sin problema».

QUÉ PASARÍA (inferencia; lo mide `probar-sin-sitio`)
  Escalar el target deja la réplica nueva en Pending («Insufficient cpu»); moverlo a cloud o edge,
  también. Lo único que queda dentro del margen del orquestador es contener la demanda o avisar.

PERSISTENCIA: hasta_retirada. Ni la demanda ni la ocupación dependen de ninguna acción; la demanda
sigue al servicio si alguien lo mueve.

EDGE Y SWAP (medido el 06/07-12-2026)
  Con `processing-service` normal en edge (2 réplicas en la campaña del 06-12-2026, 1 en la prueba
  del 07-12-2026), edge pagina a ~850–1070 páginas/s de mediana mientras dura la ocupación (en
  reposo, ~9; en s2–s4, 0). Empieza al crear la ocupación, antes de la demanda, y acaba ~3 min
  después de retirarla. La lectura de cAdvisor de edge pasa de 0,1 s a 1–4 s de mediana con picos
  en el timeout de 10 s: 2 de 3 runs de la campaña quedaron INVALIDO («edge CAÍDO») y el client de
  edge se reinició 3 veces. El pod ocupa ~66 MB (41 MB RSS + 25 MB de caché) y una segunda
  réplica comparte la imagen: 1 o 2 réplicas dan lo mismo. Variante ligera decidida por el autor
  el 07-12-2026.

RIESGO CONOCIDO: mientras dura el run no cabe ningún pod nuevo en ningún cluster miembro. Un pod
de sistema que se recreara en esa ventana (DaemonSet, Submariner, Kepler…), o el client de edge si
se recreara su pod, se quedaría en Pending hasta la retirada.

CLI (TODOS los subcomandos salvo `estado` tocan el testbed)
  python3 scenarios/s5_sobrecarga_sin_sitio.py estado
  python3 scenarios/s5_sobrecarga_sin_sitio.py preparar
  python3 scenarios/s5_sobrecarga_sin_sitio.py probar --duracion 300
  python3 scenarios/s5_sobrecarga_sin_sitio.py probar-sin-sitio
  python3 scenarios/s5_sobrecarga_sin_sitio.py revert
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

AVERIA_ID = 5
NOMBRE = "Sobrecarga sin sitio en ningún cluster"
GRUPO = "Demanda y carga"
PILAR = ["CPU", "Latencia"]
ACCION_HIPOTESIS = "LIMIT_INGRESS + ALERT_ONLY"
PERSISTENCIA = "hasta_retirada"

CLUSTER = dem.CLUSTER
NAMESPACE = dem.NAMESPACE
WORKLOAD = dem.WORKLOAD
SONDA = dem.SONDA
CLUSTERS = ("fog", "cloud", "edge")

T_MAX_SEGURIDAD_S = 900

PARAMS_POR_DEFECTO = {
    **dem.PARAMS_GENERADOR, "t_max_s": T_MAX_SEGURIDAD_S,
    "hueco_m": 25,                                  # CPU que queda libre en cada cluster
    "replicas_ocupacion": {"fog": 3, "cloud": 3, "edge": 1},   # edge: 1 desde el 07-12-2026
    "ocupacion_ligera": ["edge"],                   # clusters con la variante ligera (_batch.py)
    "edge_mem_disponible_min_mb": 150,              # MemAvailable mínima de edge ya lleno
    "edge_swap_max_mb": 900,                        # swap máxima de edge ya lleno
}

KUBE = {c: dem.KUBE_DIR / f"{c}.yaml" for c in CLUSTERS}
KUBE_KARMADA = dem.KUBE_DIR / "karmada.yaml"
PETICION_TARGET_POR_DEFECTO_M = 50

ESTADO_DIR_POR_DEFECTO = Path.home() / ".cache" / "p3" / "averias" / "s5"
GENERADOR = dem.Generador("p3-averia-s5-generador")
FICHERO_REGISTRO = "inyecciones.jsonl"

Q_CPU_NODO_FOG = ('100 * sum(rate(node_cpu_seconds_total{cluster="fog",mode!~"idle|iowait"}[1m]))'
                  ' / count(node_cpu_seconds_total{cluster="fog",mode="idle"})')
Q_EDGE_MEM_DISPONIBLE_MB = 'node_memory_MemAvailable_bytes{cluster="edge"} / 1e6'
Q_EDGE_SWAP_MB = ('(node_memory_SwapTotal_bytes{cluster="edge"}'
                  ' - node_memory_SwapFree_bytes{cluster="edge"}) / 1e6')


def _d(estado_dir) -> Path:
    return dem.estado_dir(estado_dir, ESTADO_DIR_POR_DEFECTO)


def _params(params: dict | None) -> dict:
    p = {**PARAMS_POR_DEFECTO, **(params or {})}
    p["replicas_ocupacion"] = {**PARAMS_POR_DEFECTO["replicas_ocupacion"],
                               **(params or {}).get("replicas_ocupacion", {})}
    return p


def _en_paralelo(funcion, clusters=CLUSTERS) -> dict:
    """Aplica `funcion(cluster)` a cada cluster en paralelo. Propaga la primera excepción."""
    with ThreadPoolExecutor(max_workers=len(clusters)) as ex:
        futuros = {c: ex.submit(funcion, c) for c in clusters}
        return {c: f.result() for c, f in futuros.items()}


# ============================================================
# Lecturas
# ============================================================

def peticion_cpu_target_m() -> int:
    """Lo que pide una réplica del target (50m). Es el umbral del «cluster lleno»."""
    r = dem.kubectl(KUBE["fog"], "-n", NAMESPACE, "get", "pods", "-l", f"app={WORKLOAD}",
                    "-o", "json")
    if r.returncode == 0:
        items = json.loads(r.stdout).get("items", [])
        if items:
            return batch.peticion_cpu_pod_m(items[0])
    return PETICION_TARGET_POR_DEFECTO_M


def _ocupacion(cluster: str) -> list[dict]:
    try:
        return [p for p in batch.pods(KUBE[cluster]) if not p["borrandose"]]
    except RuntimeError as e:
        return [{"error": str(e)}]


def condicion() -> dict:
    """¿Están los tres clusters llenos (no cabe una réplica del target en ninguno) y la ocupación
    lista? Todas las lecturas van en paralelo (con management saturado cada kubectl cuesta 1-3 s)."""
    with ThreadPoolExecutor(max_workers=10) as ex:
        f_cap = {c: ex.submit(batch.capacidad_cpu, KUBE[c]) for c in CLUSTERS}
        f_ocup = {c: ex.submit(_ocupacion, c) for c in CLUSTERS}
        f_pet = ex.submit(peticion_cpu_target_m)
        f_cpu = ex.submit(dem.prom, Q_CPU_NODO_FOG)
        f_mem = ex.submit(dem.prom, Q_EDGE_MEM_DISPONIBLE_MB)
        f_swap = ex.submit(dem.prom, Q_EDGE_SWAP_MB)
        pet = f_pet.result()
        clusters = {}
        for c in CLUSTERS:
            cap, ocup = f_cap[c].result(), f_ocup[c].result()
            libre = cap.get("libre_m")
            clusters[c] = {
                **cap,
                "lleno": libre is not None and libre < pet,
                "ocupacion_pods": ocup,
                "ocupacion_lista": bool(ocup) and all(p.get("fase") == "Running" and p.get("listo")
                                                      for p in ocup),
            }
        cpu_nodo, mem, swap = f_cpu.result(), f_mem.result(), f_swap.result()
    return {
        "todos_llenos": all(clusters[c]["lleno"] for c in CLUSTERS),
        "ocupacion_lista": all(clusters[c]["ocupacion_lista"] for c in CLUSTERS),
        "peticion_target_m": pet,
        "clusters": clusters,
        "cpu_nodo_fog_pct": cpu_nodo,
        "edge_mem_disponible_mb": mem,
        "edge_swap_mb": swap,
    }


def _resumen(c: dict) -> str:
    return " · ".join(f"{k} libre={v.get('libre_m')}m lleno={v['lleno']}"
                      for k, v in c["clusters"].items()) + (
        f" · edge mem={c['edge_mem_disponible_mb']} swap={c['edge_swap_mb']} MB")


# ============================================================
# Interfaz del motor
# ============================================================

def preparar(params: dict | None = None, estado_dir=None) -> dict:
    """CONDICIÓN PREVIA, antes del inicio de la guardia: llena fog, cloud y edge con
    processing-service. Si no se consigue exactamente la condición (ningún cluster con sitio para
    el target, edge con memoria suficiente), lo deshace y lanza excepción."""
    p = _params(params)
    restos = _en_paralelo(lambda c: batch.borrar(KUBE[c]))
    antes = _en_paralelo(lambda c: batch.capacidad_cpu(KUBE[c]))
    errores = {c: v for c, v in antes.items() if "error" in v}
    if errores:
        raise RuntimeError(f"no se pudo leer la capacidad: {errores}")
    reps = p["replicas_ocupacion"]
    por_replica = {c: batch.dimensionar(antes[c]["libre_m"], p["hueco_m"], reps[c])
                   for c in CLUSTERS}
    try:
        def llenar(c):
            batch.crear(KUBE[c], reps[c], por_replica[c], ligero=c in p["ocupacion_ligera"])
            return batch.esperar_listo(KUBE[c], reps[c])
        listos = _en_paralelo(llenar)
        c = condicion()
        sin_llenar = [k for k, v in c["clusters"].items() if not v["lleno"]]
        if sin_llenar:
            raise RuntimeError(f"no han quedado llenos {sin_llenar}: {_resumen(c)}; "
                               f"el target pide {c['peticion_target_m']}m")
        mem, swap = c["edge_mem_disponible_mb"], c["edge_swap_mb"]
        if mem is None or mem < p["edge_mem_disponible_min_mb"]:
            raise RuntimeError(f"edge lleno se queda sin memoria: disponible={mem} MB "
                               f"(mínimo {p['edge_mem_disponible_min_mb']})")
        if swap is None or swap > p["edge_swap_max_mb"]:
            raise RuntimeError(f"edge lleno usa demasiada swap: {swap} MB "
                               f"(máximo {p['edge_swap_max_mb']})")
    except BaseException:
        _en_paralelo(lambda k: batch.borrar(KUBE[k]))
        raise
    return {"t": dem.ahora_iso(), "restos_borrados": restos, "antes": antes,
            "cpu_por_replica_m": por_replica, "replicas": reps, "pods": listos, "condicion": c}


def inject(run_id: str, params: dict | None = None, estado_dir=None) -> dict:
    d = _d(estado_dir)
    params = _params(params)
    c = condicion()
    if not (c["todos_llenos"] and c["ocupacion_lista"]):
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
    """PRESENTE = el generador envía (como en s2) Y los tres clusters siguen llenos con la
    ocupación lista."""
    gen = GENERADOR.presencia(_d(estado_dir))
    c = condicion()
    return {"ok": gen["presente"] and c["todos_llenos"] and c["ocupacion_lista"],
            "evidencia": {"generador": gen, "condicion": c,
                          "target_registro": dem.efecto_en_target()}}


def revert(estado_dir=None) -> str:
    """Para el generador y borra la ocupación de los tres clusters. Idempotente."""
    pids = GENERADOR.parar(_d(estado_dir))
    b = _en_paralelo(lambda c: batch.borrar(KUBE[c]))
    partes = [f"generador detenido (pids {pids})" if pids else "no había generador"]
    for c in CLUSTERS:
        partes.append(f"ocupación de {c} borrada" if b[c]["habia_deployment"]
                      else f"no había ocupación en {c}")
        if b[c]["pods_restantes"]:
            partes.append(f"QUEDAN PODS EN {c}: {b[c]['pods_restantes']}")
    return "s5: " + " · ".join(partes)


def verificar_retirada(estado_dir=None) -> dict:
    """Retirada = ni generador, ni Deployment ni pods de la ocupación en ningún cluster, y todos
    vuelven a tener sitio para una réplica del target."""
    a = GENERADOR.esperar_ausencia(_d(estado_dir))
    c = condicion()
    existe = _en_paralelo(lambda k: batch.existe_deployment(KUBE[k]))
    ok = (a["ok"] and not any(existe.values())
          and not any(v["ocupacion_pods"] for v in c["clusters"].values())
          and not any(v["lleno"] for v in c["clusters"].values()))
    return {"ok": ok, "evidencia": {"generador": a, "deployment_ocupacion": existe,
                                    "condicion": c, "target": dem.efecto_en_target()}}


# ============================================================
# Pruebas manuales
# ============================================================

NOMBRE_SONDA_SITIO = "prueba-sitio"


def _pods_target() -> list[dict]:
    r = dem.kubectl(KUBE["fog"], "-n", NAMESPACE, "get", "pods", "-l", f"app={WORKLOAD}",
                    "-o", "json")
    out = []
    for p in json.loads(r.stdout).get("items", []) if r.returncode == 0 else []:
        conds = {c["type"]: c for c in p.get("status", {}).get("conditions", []) or []}
        cs = p.get("status", {}).get("containerStatuses", []) or []
        out.append({"pod": p["metadata"]["name"], "fase": p.get("status", {}).get("phase"),
                    "listo": bool(cs) and all(c.get("ready") for c in cs),
                    "motivo": conds.get("PodScheduled", {}).get("message")})
    return out


def _escalar_target(replicas: int) -> None:
    r = dem.kubectl(KUBE_KARMADA, "-n", NAMESPACE, "scale", "deployment", WORKLOAD,
                    f"--replicas={replicas}")
    if r.returncode != 0:
        raise RuntimeError(f"no se pudo escalar el target en Karmada: {r.stderr.strip()}")


def _pod_sonda_sitio(peticion_m: int) -> dict:
    """Pod de prueba con la misma petición de CPU que el target. Solo lo usa `probar-sin-sitio`:
    nunca existe durante un run."""
    return {"apiVersion": "v1", "kind": "Pod",
            "metadata": {"name": NOMBRE_SONDA_SITIO, "namespace": batch.NAMESPACE},
            "spec": {"containers": [{"name": "c", "image": batch.IMAGEN,
                                     "resources": {"requests": {"cpu": f"{peticion_m}m",
                                                                "memory": "32Mi"}}}]}}


def _sonda_sitio(cluster: str, peticion_m: int) -> dict:
    """¿Cabe en `cluster` un pod que pide lo mismo que el target? Lo crea, mira 30 s si queda
    Pending por falta de CPU y lo borra siempre."""
    k = KUBE[cluster]
    r = batch.kubectl(k, "apply", "-f", "-", entrada=json.dumps(_pod_sonda_sitio(peticion_m)))
    if r.returncode != 0:
        return {"error": r.stderr.strip()[:200]}
    res = {"pendiente_por_cpu": False, "motivo": None}
    try:
        for _ in range(10):
            time.sleep(3)
            r = batch.kubectl(k, "-n", batch.NAMESPACE, "get", "pod", NOMBRE_SONDA_SITIO,
                              "-o", "json")
            if r.returncode != 0:
                continue
            p = json.loads(r.stdout)
            conds = {x["type"]: x for x in p.get("status", {}).get("conditions", []) or []}
            motivo = conds.get("PodScheduled", {}).get("message")
            res = {"fase": p.get("status", {}).get("phase"), "motivo": motivo,
                   "pendiente_por_cpu": "Insufficient cpu" in (motivo or "")}
            if motivo or conds.get("PodScheduled", {}).get("status") == "True":
                break
    finally:
        batch.kubectl(k, "-n", batch.NAMESPACE, "delete", "pod", NOMBRE_SONDA_SITIO,
                      "--ignore-not-found", "--wait=true", "--grace-period=0", timeout=60)
    return res


def probar_sin_sitio(estado_dir=None) -> bool:
    """Con los tres clusters llenos: (1) escalar el target a 2 en Karmada deja la réplica nueva
    en Pending en fog; (2) un pod con la petición del target tampoco cabe en cloud ni en edge.
    Vuelve el target a 1, comprueba que es el mismo pod y retira la ocupación."""
    ok = False
    antes = _pods_target()
    print(f"target antes: {json.dumps(antes)}", flush=True)
    try:
        prep = preparar()
        print(f"preparada: {prep['replicas']} réplicas · {prep['cpu_por_replica_m']} m/réplica · "
              f"{_resumen(prep['condicion'])}", flush=True)
        pet = prep["condicion"]["peticion_target_m"]
        _escalar_target(2)
        pendiente = None
        for _ in range(15):
            time.sleep(3)
            pend = [p for p in _pods_target() if p["fase"] == "Pending"]
            if pend and pend[0]["motivo"]:
                pendiente = pend[0]
                break
        ok_fog = bool(pendiente) and "Insufficient cpu" in (pendiente["motivo"] or "")
        print(f"fog: réplica nueva en Pending por falta de CPU: {ok_fog} · {pendiente}", flush=True)
        otros = _en_paralelo(lambda c: _sonda_sitio(c, pet), ("cloud", "edge"))
        for c, v in otros.items():
            print(f"{c}: pod de {pet}m en Pending por falta de CPU: "
                  f"{v.get('pendiente_por_cpu')} · {v}", flush=True)
        ok = ok_fog and all(v.get("pendiente_por_cpu") for v in otros.values())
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
        print(f"retirada verificada={r['ok']} · {_resumen(r['evidencia']['condicion'])}",
              flush=True)
        ok = ok and r["ok"]
    print("PRUEBA", "OK" if ok else "FALLIDA", flush=True)
    return ok


def probar(duracion_s: int, estado_dir=None) -> bool:
    """Preparar + inyectar, vigilar cada 15 s, retirar SIEMPRE y verificar la retirada."""
    d = _d(estado_dir)
    run_id = f"s5-prueba-{datetime.now():%Y%m%d-%H%M%S}"
    ok = True
    try:
        prep = preparar()
        print(f"preparada: {_resumen(prep['condicion'])}", flush=True)
        print("esperando 60 s con la flota llena y sin demanda (como la línea base)…", flush=True)
        for _ in range(4):
            time.sleep(15)
            c = condicion()
            print(f"   {_resumen(c)} · cpu_nodo_fog={c['cpu_nodo_fog_pct']} "
                  f"target={json.dumps(dem.efecto_en_target())}", flush=True)
        reg = inject(run_id, None, d)
        print(f"inyectada · pids {reg['pids']} · destino {reg['destino']}", flush=True)
        filas = dem.vigilar(verificar_activa, d, duracion_s)
        ok = all(f["activa"] for f in filas)
        if not ok:
            print("AVISO: la avería no estuvo presente en todas las lecturas", flush=True)
    finally:
        print(revert(d), flush=True)
        r = verificar_retirada(d)
        print(f"retirada verificada={r['ok']} · {_resumen(r['evidencia']['condicion'])}",
              flush=True)
        ok = ok and r["ok"]
    print("PRUEBA", "OK" if ok else "FALLIDA", flush=True)
    return ok


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    sub = ap.add_subparsers(dest="modo", required=True)
    e = sub.add_parser("estado", help="solo lectura")
    pr = sub.add_parser("preparar", help="llenar los tres clusters (TOCA EL TESTBED)")
    p = sub.add_parser("probar", help="preparar, inyectar, vigilar y retirar (TOCA EL TESTBED)")
    p.add_argument("--duracion", type=int, default=300)
    s = sub.add_parser("probar-sin-sitio", help="comprobar que no cabe nada (TOCA EL TESTBED)")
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
