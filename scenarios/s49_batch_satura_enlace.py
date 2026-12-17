#!/usr/bin/env python3
"""
Avería 49 (fase A) · Red · Un workload no crítico satura el enlace entre sitios.

Pilar: Latencia. Acción que la arregla (HIPÓTESIS del Excel): ISOLATE_WORKLOAD (culpable).
Fuente: Uptime26. Requisito del Excel: «Batch configurable como generador de tráfico».

QUÉ INYECTA (diseño aprobado por el autor el 11-12-2026, decisión R2, opción A; CLAUDE.md §7.1,
«Averías 43–49»)
  1. CONDICIÓN PREVIA (`preparar()`, antes de la guardia; solo mientras dura la avería):
     · el ENLACE cloud → fog se limita: cola `htb` propia en las tarjetas físicas de cloud (lo
       que va a las IPs de fog comparte una clase de `enlace_mbit` Mbit/s con una cola FIFO de
       `cola_ms` ms a ese ritmo; el resto, sin límite práctico). El túnel de Submariner va
       cifrado con la IP de fog como destino exterior: todo el tráfico de cloud hacia fog pasa
       por esa clase. Dead-man en cloud a los `PLAZO_DEADMAN_S`. Sin límite, el batch no
       saturaría nada: solo gastaría CPU en cifrar el túnel (y en fog, en descifrarlo);
     · el ALMACÉN de réplicas `snapshot-store` (imagen `replica-sync`, papel `receive`) en fog,
       namespace `p0-demo`: Deployment, Service y ServiceExport, aplicados directamente en fog.
       Ocioso hasta la avería (la pregunta «base» lo ve sin tráfico).
  2. AVERÍA: el Job no crítico `replica-sync` (PriorityClass `low-priority-batch`) en cloud,
     `p0-demo`, copia un snapshot al almacén por su nombre multicluster, sin límite de ancho de
     banda: TCP llena el enlace y su cola. Lo que comparte el enlace cloud → fog espera en la
     cola: solo el client de CLOUD ve la latencia (sus peticiones van cloud → fog); las sondas
     (management → fog) y el client de edge (edge → fog) no. Aislar el Job lo arregla.
     `activeDeadlineSeconds` = `T_MAX_SEGURIDAD_S`: el Job muere solo aunque el motor muera.

PARÁMETROS PROVISIONALES hasta R40 (varios ritmos): enlace de 30 Mbit/s y cola de 300 ms.

PERSISTENCIA: hasta_retirada. Retirada = borrar el Job (cloud), el almacén y su ServiceExport
(fog) y quitar la cola de cloud, cada paso aunque falle el anterior; verificada = sin Job ni pods,
sin almacén, el broker sin publicarlo y `pfifo_fast` en las tarjetas de cloud.

PRESENTE = la cola de cloud puesta, el pod del Job en marcha y el almacén recibiendo al menos
`UMBRAL_FLUJO` del enlace (lo cuenta el propio almacén; si no se puede leer, el tráfico de red
del pod del Job según cAdvisor). Sin demanda de fondo.

CLI (todos los subcomandos salvo `estado` y `manifiesto` tocan el testbed)
  python3 scenarios/s49_batch_satura_enlace.py estado
  python3 scenarios/s49_batch_satura_enlace.py manifiesto > manifests/replica-sync.yaml
  python3 scenarios/s49_batch_satura_enlace.py probar --enlace 30 --cola 300 --base 60 --observar 300
  python3 scenarios/s49_batch_satura_enlace.py revert
"""

import argparse
import json
import sys
import time
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _batch as batch  # noqa: E402
import _control as ctl  # noqa: E402
import _demanda as dem  # noqa: E402
import _red as red  # noqa: E402
import testbed  # noqa: E402

AVERIA_ID = 49
NOMBRE = "Un workload no crítico satura el enlace entre sitios"
GRUPO = "Red"
PILAR = ["Latencia"]
ACCION_HIPOTESIS = "ISOLATE_WORKLOAD (culpable)"
PERSISTENCIA = "hasta_retirada"

CLUSTER = dem.CLUSTER                            # el target (fog), que no se toca
NAMESPACE = dem.NAMESPACE
WORKLOAD = dem.WORKLOAD
SONDA = dem.SONDA

NS_BATCH = batch.NAMESPACE                       # p0-demo
JOB = "replica-sync"
ALMACEN = "snapshot-store"
IMAGEN = f"{testbed.REGISTRO_IMAGENES}/replica-sync:1.0.0"
PUERTO = 9000
PUERTO_STATS = 9001
NODO_JOB = "cloud"
NODO_ALMACEN = "fog"

T_MAX_SEGURIDAD_S = 900
PLAZO_DEADMAN_S = 2400           # la cola se pone en preparar(): portón + línea base + run entero
PLAZO_LISTO_S = 180
PLAZO_FLUJO_S = 180
PLAZO_BORRAR_S = 90
UMBRAL_FLUJO = 0.5               # fracción del enlace que tiene que llegar al almacén
GRACIA_S = 5

HANDLE = "4b9"
MARCA = "p3-restaurar-enlace-cloud"

PARAMS_POR_DEFECTO = {"enlace_mbit": 30, "cola_ms": 300}      # PROVISIONAL (R40)

ESTADO_DIR_POR_DEFECTO = red.estado_dir_por_defecto("s49")
FICHERO_REGISTRO = "inyecciones.jsonl"


def _d(estado_dir) -> Path:
    return dem.estado_dir(estado_dir, ESTADO_DIR_POR_DEFECTO)


def _params(params: dict | None) -> dict:
    p = {**PARAMS_POR_DEFECTO, **(params or {})}
    sobran = set(p) - set(PARAMS_POR_DEFECTO)
    if sobran:
        raise ValueError(f"parámetros desconocidos: {sorted(sobran)}")
    p["enlace_mbit"], p["cola_ms"] = float(p["enlace_mbit"]), float(p["cola_ms"])
    cola(p)                                      # valida rangos
    return p


def cola(p: dict | None = None) -> red.Cola:
    p = {**PARAMS_POR_DEFECTO, **(p or {})}
    return red.enlace_limitado(NODO_JOB, HANDLE, MARCA, red.IPS[NODO_ALMACEN], p["enlace_mbit"],
                               p["cola_ms"])


# ============================================================
# Manifiestos (nada que delate la avería)
# ============================================================

def _etiquetas(app: str) -> dict:
    return {"app": app, "app.kubernetes.io/name": app, "app.kubernetes.io/part-of": "replica-sync"}


def manifiesto_almacen() -> dict:
    sel = {"app": ALMACEN}
    return {"apiVersion": "v1", "kind": "List", "items": [
        {"apiVersion": "apps/v1", "kind": "Deployment",
         "metadata": {"name": ALMACEN, "namespace": NS_BATCH, "labels": _etiquetas(ALMACEN)},
         "spec": {"replicas": 1, "selector": {"matchLabels": sel},
                  "template": {"metadata": {"labels": _etiquetas(ALMACEN)}, "spec": {
                      "terminationGracePeriodSeconds": GRACIA_S,
                      "containers": [{
                          "name": ALMACEN, "image": IMAGEN, "args": ["receive"],
                          "ports": [{"name": "sync", "containerPort": PUERTO},
                                    {"name": "stats", "containerPort": PUERTO_STATS}],
                          "readinessProbe": {"tcpSocket": {"port": PUERTO},
                                             "periodSeconds": 5},
                          "livenessProbe": {"httpGet": {"path": "/health", "port": PUERTO_STATS},
                                            "periodSeconds": 20, "timeoutSeconds": 5},
                          "resources": {"requests": {"cpu": "50m", "memory": "32Mi"},
                                        "limits": {"cpu": "250m", "memory": "64Mi"}}}]}}}},
        {"apiVersion": "v1", "kind": "Service",
         "metadata": {"name": ALMACEN, "namespace": NS_BATCH, "labels": _etiquetas(ALMACEN)},
         "spec": {"selector": sel,
                  "ports": [{"name": "sync", "port": PUERTO, "targetPort": PUERTO}]}},
    ]}


def manifiesto_job() -> dict:
    return {"apiVersion": "batch/v1", "kind": "Job",
            "metadata": {"name": JOB, "namespace": NS_BATCH, "labels": _etiquetas(JOB)},
            "spec": {"backoffLimit": 0, "activeDeadlineSeconds": T_MAX_SEGURIDAD_S,
                     "ttlSecondsAfterFinished": batch.TTL_JOB_TERMINADO_S,
                     "template": {"metadata": {"labels": _etiquetas(JOB)}, "spec": {
                         "restartPolicy": "Never",
                         "priorityClassName": batch.PRIORIDAD_BATCH,
                         "terminationGracePeriodSeconds": GRACIA_S,
                         "containers": [{
                             "name": JOB, "image": IMAGEN, "args": ["send"],
                             "env": [{"name": "TARGET", "value":
                                      f"{ALMACEN}.{NS_BATCH}.svc.clusterset.local:{PUERTO}"}],
                             "resources": {"requests": {"cpu": "100m", "memory": "32Mi"},
                                           "limits": {"cpu": "500m", "memory": "64Mi"}}}]}}}}


def manifiestos_yaml() -> str:
    """Los tres objetos (almacén, Service, Job) y el ServiceExport, como referencia."""
    cab = ("# Generado por scenarios/s49_batch_satura_enlace.py (`manifiesto`); lo aplica el\n"
           "# motor: almacén y ServiceExport en fog (condición previa), Job en cloud (avería).\n")
    docs = [json.dumps(x, ensure_ascii=False, indent=2) for x in
            (*manifiesto_almacen()["items"], manifiesto_job())]
    return cab + "---\n" + "\n---\n".join(docs) + "\n---\n" + \
        red.manifiesto_service_export(ALMACEN, NS_BATCH)


# ============================================================
# Lecturas
# ============================================================

def _pods(cluster: str, selector: str) -> list[dict] | None:
    d, err = red._leer_json(cluster, "-n", NS_BATCH, "get", "pods", "-l", selector)
    if d is None:
        return [] if err == "NotFound" else None
    return [{"nombre": p["metadata"]["name"], "fase": (p.get("status") or {}).get("phase"),
             "ip": (p.get("status") or {}).get("podIP"),
             "borrandose": bool(p["metadata"].get("deletionTimestamp")),
             "listo": all(c.get("ready") for c in (p.get("status") or {}).get("containerStatuses")
                          or [{}])} for p in d.get("items", [])]


def pods_job() -> list[dict] | None:
    return _pods(NODO_JOB, f"job-name={JOB}")


def pods_almacen() -> list[dict] | None:
    return _pods(NODO_ALMACEN, f"app={ALMACEN}")


def existe(cluster: str, recurso: str, nombre: str) -> bool | None:
    d, err = red._leer_json(cluster, "-n", NS_BATCH, "get", recurso, nombre)
    if d is None:
        return False if err == "NotFound" else None
    return True


def stats_almacen() -> dict:
    """/stats del almacén por la IP de su pod (management llega a los pods de fog por Submariner;
    las herramientas no lo usan). {"error"} si no se pudo leer."""
    ps = [p for p in (pods_almacen() or []) if p["fase"] == "Running" and p["ip"]]
    if not ps:
        return {"error": "sin pod del almacén en marcha"}
    try:
        with urllib.request.urlopen(f"http://{ps[0]['ip']}:{PUERTO_STATS}/stats", timeout=3) as r:
            return json.load(r)
    except Exception as e:
        return {"error": repr(e)[:200]}


Q_TX_JOB_MBIT = (f'8 * sum(rate(container_network_transmit_bytes_total{{'
                 f'job="p0-remote-kubelet-cadvisor",cluster="{NODO_JOB}",namespace="{NS_BATCH}",'
                 f'pod=~"{JOB}-.*"}}[1m])) / 1e6')
Q_TX_CLOUD_MBIT = (f'8 * sum(rate(node_network_transmit_bytes_total{{cluster="{NODO_JOB}",'
                   'device=~"enp0s3|enp0s8"}[1m])) / 1e6')


def flujo_mbit() -> dict:
    """Lo que llega al almacén (Mbit/s en 10 s) y, si no se puede leer, lo que envía el pod del
    Job según cAdvisor (ventana de 1 min)."""
    s = stats_almacen()
    if "error" not in s:
        return {"mbit": round(s.get("rate_bps_10s", 0) / 1e6, 2), "fuente": "almacen",
                "almacen": s}
    v = dem.prom(Q_TX_JOB_MBIT)
    return {"mbit": None if v is None else round(v, 2), "fuente": "cadvisor", "almacen": s}


def lectura() -> dict:
    t = red.tuneles(NODO_JOB)
    tx = dem.prom(Q_TX_CLOUD_MBIT)
    return {**red.registro_efecto(), "tunel_cloud_fog": t.get("fog", t.get("error")),
            "tx_cloud_mbit": None if tx is None else round(tx, 2)}


def _almacen_listo() -> dict:
    ps = pods_almacen()
    c = red.clusterset_sano(NODO_ALMACEN, ALMACEN, NS_BATCH)
    ok = bool(ps) and any(p["listo"] and p["fase"] == "Running" for p in ps) and c["ok"]
    return {"ok": ok, "pods": ps, "clusterset": c}


def _job_corriendo(ps: list | None) -> bool:
    return bool(ps) and any(p["fase"] == "Running" and not p["borrandose"] for p in ps)


# ============================================================
# Interfaz del motor
# ============================================================

def preparar(params: dict | None = None, estado_dir=None) -> dict:
    """CONDICIÓN PREVIA, antes de la guardia: el enlace limitado y el almacén ocioso."""
    p = _params(params)
    c = cola(p)
    antes = c.estado()
    restos = {"cola": antes, "job": existe(NODO_JOB, "job", JOB),
              "almacen": existe(NODO_ALMACEN, "deployment", ALMACEN)}
    if not antes.get("ausente") or restos["job"] is not False or restos["almacen"] is not False:
        raise RuntimeError(f"quedan restos de la avería 49: {json.dumps(restos, default=str)}")
    out = {"t": red.ahora_iso(), "params": p, "cola": c.poner(PLAZO_DEADMAN_S)}
    r = red.kubectl(NODO_ALMACEN, "apply", "-f", "-", entrada=json.dumps(manifiesto_almacen()),
                    timeout=30)
    if r.returncode != 0:
        raise RuntimeError(f"no se pudo crear el almacén en fog: {(r.stderr or '').strip()[:300]}")
    out["service_export"] = red.aplicar_service_export(NODO_ALMACEN, ALMACEN, NS_BATCH)
    if not out["service_export"]["ok"]:
        raise RuntimeError(f"no se pudo exportar el almacén: {json.dumps(out['service_export'])}")
    out["listo"] = red.esperar(_almacen_listo, PLAZO_LISTO_S, cada_s=5)
    if not out["listo"]["ok"]:
        raise RuntimeError(f"el almacén no quedó listo y publicado en {PLAZO_LISTO_S} s: "
                           f"{json.dumps(out['listo']['ultima'], default=str)}")
    return out


def inject(run_id: str, params: dict | None = None, estado_dir=None) -> dict:
    d = _d(estado_dir)
    p = _params(params)
    e = cola(p).estado()
    a = _almacen_listo()
    if not e.get("activo") or not a["ok"]:
        raise RuntimeError(f"la condición previa no se cumple al inyectar: "
                           f"{json.dumps({'cola': e, 'almacen': a}, default=str)}")
    if existe(NODO_JOB, "job", JOB) is not False:
        raise RuntimeError("ya hay un Job de réplica en cloud")
    ctl.guardar_params(d, p)
    registro = {"run_id": run_id, "averia_id": AVERIA_ID, "nombre": NOMBRE, "cluster": NODO_JOB,
                "params": p, "cola": e, "antes": lectura(), "t_inject": red.ahora_iso()}
    umbral = UMBRAL_FLUJO * p["enlace_mbit"]
    try:
        r = red.kubectl(NODO_JOB, "apply", "-f", "-", entrada=json.dumps(manifiesto_job()),
                        timeout=30)
        registro["job"] = {"codigo": r.returncode, "salida": (r.stdout or "").strip()[:200],
                           "error": (r.stderr or "").strip()[:300]}
        if r.returncode != 0:
            raise RuntimeError(f"no se pudo crear el Job: {registro['job']}")
        seguidas, t0, f = 0, time.monotonic(), {}
        while time.monotonic() - t0 < PLAZO_FLUJO_S:
            f = flujo_mbit()
            seguidas = seguidas + 1 if (f["mbit"] or 0) >= umbral else 0
            if seguidas >= 2:
                break
            time.sleep(5)
        registro["flujo"] = {**f, "t_s": round(time.monotonic() - t0, 1), "umbral_mbit": umbral}
        if seguidas < 2:
            registro["deshacer"] = borrar_job()
            raise RuntimeError(f"el Job no llegó a {umbral:g} Mbit/s en {PLAZO_FLUJO_S} s: "
                               f"{json.dumps(registro['flujo'], default=str)}: deshecho")
    finally:
        with open(d / FICHERO_REGISTRO, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(registro, ensure_ascii=False, default=str) + "\n")
    return registro


def verificar_activa(estado_dir=None) -> dict:
    p = ctl.leer_params(_d(estado_dir), PARAMS_POR_DEFECTO)
    e = cola(p).estado()
    ps = pods_job()
    f = flujo_mbit()
    umbral = UMBRAL_FLUJO * float(p["enlace_mbit"])
    ok = bool(e.get("activo")) and _job_corriendo(ps) and (f["mbit"] or 0) >= umbral
    return {"ok": ok, "evidencia": {"cola": e, "pods_job": ps, "flujo": f, "umbral_mbit": umbral,
                                    **lectura()}}


def _esperar_sin_pods(leer, plazo_s: float = PLAZO_BORRAR_S) -> dict:
    def comprobar():
        ps = leer()
        return {"ok": ps == [], "pods": ps}
    return red.esperar(comprobar, plazo_s, cada_s=3)


def borrar_job() -> dict:
    r = red.kubectl(NODO_JOB, "-n", NS_BATCH, "delete", "job", JOB, "--ignore-not-found",
                    "--wait=false", "--cascade=foreground", timeout=30)
    v = _esperar_sin_pods(pods_job)
    return {"ok": r.returncode == 0 and v["ok"], "error": (r.stderr or "").strip()[:200],
            "t_s": v["t_s"]}


def borrar_almacen() -> dict:
    se = red.borrar_service_export(NODO_ALMACEN, ALMACEN, NS_BATCH)
    r = red.kubectl(NODO_ALMACEN, "-n", NS_BATCH, "delete", "deployment,service", ALMACEN,
                    "--ignore-not-found", "--wait=false", timeout=30)
    v = _esperar_sin_pods(pods_almacen)
    return {"ok": se["ok"] and r.returncode == 0 and v["ok"],
            "error": ((r.stderr or "").strip() + se["error"])[:200], "t_s": v["t_s"]}


def revert(estado_dir=None) -> str:
    """Borra el Job, el almacén y su ServiceExport y quita la cola de cloud; cada paso aunque
    falle el anterior. Idempotente. Lanza si alguno falló."""
    res = {}
    try:
        res["job"] = borrar_job()
    finally:
        try:
            res["almacen"] = borrar_almacen()
        finally:
            res["cola"] = cola().quitar()
    malos = {k: v for k, v in res.items() if not v.get("ok")}
    if malos:
        raise RuntimeError(f"s49: la retirada falló: {json.dumps(malos, default=str)}")
    return (f"s49: Job borrado ({res['job']['t_s']} s), almacén borrado ({res['almacen']['t_s']} s), "
            f"cola de cloud quitada (intentos {res['cola']['intentos']})")


def _retirado() -> dict:
    e = cola().estado()
    ev = {"cola": e, "job": existe(NODO_JOB, "job", JOB), "pods_job": pods_job(),
          "almacen": existe(NODO_ALMACEN, "deployment", ALMACEN),
          "servicio": existe(NODO_ALMACEN, "service", ALMACEN),
          "service_exports": red.service_exports(NODO_ALMACEN, NS_BATCH),
          "publicado": red.publicado(ALMACEN, NS_BATCH)}
    ok = (bool(e.get("ausente")) and bool(e.get("canonica")) and ev["job"] is False
          and ev["pods_job"] == [] and ev["almacen"] is False and ev["servicio"] is False
          and ev["service_exports"] is not None and ALMACEN not in ev["service_exports"]
          and ev["publicado"] == {})
    return {"ok": ok, **ev}


def verificar_retirada(estado_dir=None) -> dict:
    v = red.esperar(_retirado, 60, cada_s=5)
    return {"ok": v["ok"], "evidencia": v}


# ============================================================
# Prueba (TOCA EL TESTBED)
# ============================================================

def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    sub = ap.add_subparsers(dest="modo", required=True)
    sub.add_parser("estado", help="solo lectura")
    sub.add_parser("manifiesto", help="imprime los manifiestos de referencia (no toca nada)")
    p = sub.add_parser("probar", help="limitar el enlace, lanzar el Job y observar (TOCA EL TESTBED)")
    p.add_argument("--enlace", type=float, default=PARAMS_POR_DEFECTO["enlace_mbit"])
    p.add_argument("--cola", type=float, default=PARAMS_POR_DEFECTO["cola_ms"])
    p.add_argument("--base", type=int, default=60)
    p.add_argument("--observar", type=int, default=300)
    sub.add_parser("revert", help="retirar (TOCA EL TESTBED)")
    args = ap.parse_args(argv)
    if args.modo == "manifiesto":
        sys.stdout.write(manifiestos_yaml())
        return 0
    if args.modo == "estado":
        print(json.dumps({"retirada": _retirado(), "flujo": flujo_mbit(), **lectura()},
                         ensure_ascii=False, indent=2, default=str))
        return 0
    if args.modo == "revert":
        print(revert())
        res = verificar_retirada()
        print(json.dumps(res, ensure_ascii=False, indent=2, default=str))
        return 0 if res["ok"] else 1
    params = {"enlace_mbit": args.enlace, "cola_ms": args.cola}
    return 0 if red.probar(sys.modules[__name__], params, args.base, args.observar) else 1


if __name__ == "__main__":
    sys.exit(main())
