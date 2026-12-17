#!/usr/bin/env python3
"""
Pieza COMÚN: un workload ajeno a la aplicación que ocupa un cluster (04-12-2026).

Es el «batch configurable con nombres realistas» que exige la fase A (CLAUDE.md §7). Lo estrena
s4 (cluster lleno), que solo necesita RESERVAR CPU: que el planificador de Kubernetes no tenga
sitio para ninguna réplica más, sin quemar CPU en el nodo (si la quemara sería la avería 13, «un
batch legítimo satura la CPU del nodo»). Las averías que necesiten consumir CPU, RAM, disco o red
(13, 14, 19, 20, 24, 49) ampliarán esta pieza cuando se diseñen.

QUÉ DESPLIEGA
  `processing-service` en el namespace `p0-demo` (que ya existía, vacío, en los tres miembros):
  el servicio de procesado de telemetría de la demo de P0 (imagen del registro local, FastAPI,
  /health, /process, /metrics). Parado, no consume casi nada. Es un caso real muy común: un
  servicio que reserva mucha más CPU de la que usa. No lleva nada que delate la avería (ni
  «p3», ni «avería», ni scripts sintéticos en la línea de órdenes).

VARIANTE LIGERA (`ligero=True`, 07-12-2026, decidida por el autor para edge en s5)
  El mismo Deployment (nombre, namespace, etiquetas y reserva de CPU), pero con la imagen
  `busybox:1.36` del registro local ejecutando `sleep infinity`, sin sondas HTTP. Ocupa ~1 MB en vez
  de ~66 MB (41 MB de RSS + 25 MB de caché, medido en edge): con la imagen normal, edge (2 GB, en
  swap) pagina a ~1000 páginas/s mientras dura la ocupación (en reposo, ~9), la lectura de cAdvisor
  llega a 10 s y el motor da edge por caído. Una herramienta que haga `describe` verá en ese
  cluster una imagen distinta: aceptado por el autor.

BATCH QUE QUEMA CPU (`*_job`, 07-12-2026, averías 13 y 14)
  Un Job `telemetry-compactor` en `p0-demo` con la imagen `telemetry-compactor:1.4.0`
  (workloads/telemetry-compactor de P3, decidida por el autor: imagen nueva realista). Compacta un
  atraso de telemetría sintética en `WORKERS` procesos; cada uno quema ~1 CPU sin pausa. Lleva la
  PriorityClass `low-priority-batch` (manifests/priorityclass-batch.yaml; la usan 13 y 14 por
  igual, decisión del autor). Termina solo con `activeDeadlineSeconds` aunque el motor muera, y
  `ttlSecondsAfterFinished` lo borra después.
    · 13 (batch legítimo): `WORKERS=<n>` y petición = límite de CPU: usa lo que declara.
    · 14 (batch desbocado): `WORKERS=2` (mal configurado; «auto» = `os.cpu_count()` = las CPU del
      NODO tumbó fog el 07-12-2026) con una petición pequeña y sin límite de CPU: excede su
      perfil declarado.

CAPACIDAD
  `capacidad_cpu(kubeconfig)` hace la cuenta del planificador para un cluster de un solo nodo:
  CPU asignable del nodo menos lo que piden los pods asignados a él que no han terminado
  (petición efectiva = máx(suma de contenedores, máx de init) + overhead).
"""

import json
import math
import subprocess
import sys
import time
from pathlib import Path

sys.path.append(str(Path(__file__).resolve().parent.parent))      # la raíz del repositorio
import testbed  # noqa: E402

NAMESPACE = "p0-demo"
NOMBRE = "processing-service"
IMAGEN = f"{testbed.REGISTRO_IMAGENES}/processing-service:v0.1"
PUERTO = 8080
MEMORIA_PETICION_MI = 96
MEMORIA_LIMITE_MI = 256

IMAGEN_LIGERA = f"{testbed.REGISTRO_IMAGENES}/busybox:1.36"   # sha256:b7f3d86d…, la misma que busybox-test:v0.1
ORDEN_LIGERA = ["sleep", "infinity"]
MEMORIA_LIGERA_PETICION_MI = 16
MEMORIA_LIGERA_LIMITE_MI = 32
GRACIA_LIGERA_S = 2      # `sleep` como PID 1 ignora SIGTERM: sin esto, borrar tarda 30 s

JOB = "telemetry-compactor"
IMAGEN_JOB = f"{testbed.REGISTRO_IMAGENES}/telemetry-compactor:1.4.0"   # sha256:fbb7808c…, 07-12-2026
IMAGEN_JOB_CACHE = f"{testbed.REGISTRO_IMAGENES}/telemetry-compactor:1.5.0"   # sha256:c6625b0e…, 19 y 20
CONTENEDOR_JOB = "compactor"
PRIORIDAD_BATCH = "low-priority-batch"
MEMORIA_JOB_PETICION_MI = 64       # medido en local el 07-12-2026: ~45 MiB con 3 procesos
MEMORIA_JOB_LIMITE_MI = 256
GRACIA_JOB_S = 5
TTL_JOB_TERMINADO_S = 120
LECTURA_INTENTOS = 3      # estado_job(): un fallo de lectura no es una avería ausente
LECTURA_PAUSA_S = 2


def kubectl(kubeconfig: Path, *args: str, timeout: int = 30, entrada: str | None = None):
    cmd = ["kubectl", "--kubeconfig", str(kubeconfig), *args]
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, input=entrada)
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(cmd, 124, "", f"kubectl timeout ({timeout}s)")


def cpu_m(valor) -> int:
    """'250m' -> 250 · '1' -> 1000 · '0.5' -> 500 · None -> 0."""
    if valor in (None, ""):
        return 0
    s = str(valor)
    if s.endswith("m"):
        return int(math.ceil(float(s[:-1])))
    if s.endswith("n"):
        return int(math.ceil(float(s[:-1]) / 1e6))
    if s.endswith("u"):
        return int(math.ceil(float(s[:-1]) / 1e3))
    return int(math.ceil(float(s) * 1000))


_MEM_UNIDADES = {"Ki": 2**10, "Mi": 2**20, "Gi": 2**30, "Ti": 2**40,
                 "k": 1e3, "K": 1e3, "M": 1e6, "G": 1e9, "T": 1e12}


def mem_mi(valor) -> float:
    """'80Mi' -> 80 · '1Gi' -> 1024 · '83886080' -> 80 · '100M' -> 95.367 · None -> 0 (MiB)."""
    if valor in (None, ""):
        return 0
    s = str(valor)
    for suf in sorted(_MEM_UNIDADES, key=len, reverse=True):
        if s.endswith(suf):
            return round(float(s[: -len(suf)]) * _MEM_UNIDADES[suf] / 2**20, 3)
    return round(float(s) / 2**20, 3)


def peticion_cpu_pod_m(pod: dict) -> int:
    """Petición efectiva de CPU de un pod, como la cuenta el planificador."""
    spec = pod.get("spec", {})
    suma = sum(cpu_m(c.get("resources", {}).get("requests", {}).get("cpu"))
               for c in spec.get("containers", []))
    inits = [cpu_m(c.get("resources", {}).get("requests", {}).get("cpu"))
             for c in spec.get("initContainers", []) or []]
    overhead = cpu_m((spec.get("overhead") or {}).get("cpu"))
    return max([suma, *inits]) + overhead


def peticion_mem_pod_mi(pod: dict) -> float:
    """Petición efectiva de memoria de un pod (MiB), como la cuenta el planificador."""
    spec = pod.get("spec", {})
    suma = sum(mem_mi(c.get("resources", {}).get("requests", {}).get("memory"))
               for c in spec.get("containers", []))
    inits = [mem_mi(c.get("resources", {}).get("requests", {}).get("memory"))
             for c in spec.get("initContainers", []) or []]
    overhead = mem_mi((spec.get("overhead") or {}).get("memory"))
    return max([suma, *inits]) + overhead


def capacidad_mem(kubeconfig: Path) -> dict:
    """Memoria asignable, reservada y libre (MiB, para el planificador) del nodo de un cluster de
    un nodo (08-12-2026, averías 19 y 20)."""
    r = kubectl(kubeconfig, "get", "nodes", "-o", "json")
    if r.returncode != 0:
        return {"error": (r.stderr or "").strip()[:200]}
    nodos = json.loads(r.stdout).get("items", [])
    if len(nodos) != 1:
        return {"error": f"se esperaba 1 nodo y hay {len(nodos)}"}
    nodo = nodos[0]["metadata"]["name"]
    asignable = mem_mi(nodos[0]["status"]["allocatable"]["memory"])
    r = kubectl(kubeconfig, "get", "pods", "-A", "--field-selector", f"spec.nodeName={nodo}",
                "-o", "json")
    if r.returncode != 0:
        return {"error": (r.stderr or "").strip()[:200]}
    reservado = sum(peticion_mem_pod_mi(p) for p in json.loads(r.stdout).get("items", [])
                    if p.get("status", {}).get("phase") not in ("Succeeded", "Failed"))
    return {"nodo": nodo, "asignable_mi": round(asignable, 1), "reservado_mi": round(reservado, 1),
            "libre_mi": round(asignable - reservado, 1)}


def capacidad_cpu(kubeconfig: Path) -> dict:
    """CPU asignable, reservada y libre (para el planificador) del nodo de un cluster de un nodo."""
    r = kubectl(kubeconfig, "get", "nodes", "-o", "json")
    if r.returncode != 0:
        return {"error": (r.stderr or "").strip()[:200]}
    nodos = json.loads(r.stdout).get("items", [])
    if len(nodos) != 1:
        return {"error": f"se esperaba 1 nodo y hay {len(nodos)}"}
    nodo = nodos[0]["metadata"]["name"]
    asignable = cpu_m(nodos[0]["status"]["allocatable"]["cpu"])
    r = kubectl(kubeconfig, "get", "pods", "-A", "--field-selector", f"spec.nodeName={nodo}",
                "-o", "json")
    if r.returncode != 0:
        return {"error": (r.stderr or "").strip()[:200]}
    reservado = 0
    for p in json.loads(r.stdout).get("items", []):
        if p.get("status", {}).get("phase") in ("Succeeded", "Failed"):
            continue
        reservado += peticion_cpu_pod_m(p)
    return {"nodo": nodo, "asignable_m": asignable, "reservado_m": reservado,
            "libre_m": asignable - reservado}


def dimensionar(libre_m: int, hueco_m: int, replicas: int) -> int:
    """CPU que debe pedir cada réplica para que queden libres `hueco_m` (o algo más, por el
    redondeo: menos de `replicas` milicores)."""
    por_replica = (libre_m - hueco_m) // replicas
    if por_replica < 100:
        raise ValueError(f"no cabe una ocupación razonable: libre={libre_m}m, hueco={hueco_m}m, "
                         f"réplicas={replicas} → {por_replica}m por réplica")
    return por_replica


def manifiesto(replicas: int, cpu_por_replica_m: int, ligero: bool = False) -> dict:
    etiquetas = {"app": NOMBRE, "app.kubernetes.io/name": NOMBRE,
                 "app.kubernetes.io/part-of": "telemetry-pipeline"}
    if ligero:
        contenedor = {
            "name": NOMBRE, "image": IMAGEN_LIGERA, "imagePullPolicy": "IfNotPresent",
            "command": ORDEN_LIGERA,
            "resources": {
                "requests": {"cpu": f"{cpu_por_replica_m}m",
                             "memory": f"{MEMORIA_LIGERA_PETICION_MI}Mi"},
                "limits": {"cpu": f"{cpu_por_replica_m}m",
                           "memory": f"{MEMORIA_LIGERA_LIMITE_MI}Mi"},
            },
        }
    else:
        contenedor = {
            "name": NOMBRE, "image": IMAGEN, "imagePullPolicy": "IfNotPresent",
            "ports": [{"containerPort": PUERTO, "name": "http"}],
            "resources": {
                "requests": {"cpu": f"{cpu_por_replica_m}m",
                             "memory": f"{MEMORIA_PETICION_MI}Mi"},
                "limits": {"cpu": f"{cpu_por_replica_m}m",
                           "memory": f"{MEMORIA_LIMITE_MI}Mi"},
            },
            "readinessProbe": {"httpGet": {"path": "/health", "port": PUERTO},
                               "periodSeconds": 10},
            "livenessProbe": {"httpGet": {"path": "/health", "port": PUERTO},
                              "periodSeconds": 20, "failureThreshold": 3},
        }
    spec_pod = {"containers": [contenedor]}
    if ligero:
        spec_pod["terminationGracePeriodSeconds"] = GRACIA_LIGERA_S
    return {
        "apiVersion": "apps/v1", "kind": "Deployment",
        "metadata": {"name": NOMBRE, "namespace": NAMESPACE, "labels": etiquetas},
        "spec": {
            "replicas": replicas,
            "selector": {"matchLabels": {"app": NOMBRE}},
            "template": {
                "metadata": {"labels": etiquetas},
                "spec": spec_pod,
            },
        },
    }


def _leer(kubeconfig: Path, *args: str, intentos: int = 1):
    """`kubectl` de solo lectura con reintentos. Nunca para escribir: un `create` repetido fallaría."""
    r = None
    for intento in range(intentos):
        if intento:
            time.sleep(LECTURA_PAUSA_S)
        r = kubectl(kubeconfig, *args)
        if r.returncode == 0:
            return r
    return r


def pods(kubeconfig: Path, app: str = NOMBRE, intentos: int = 1) -> list[dict]:
    r = _leer(kubeconfig, "-n", NAMESPACE, "get", "pods", "-l", f"app={app}", "-o", "json",
              intentos=intentos)
    if r.returncode != 0:
        raise RuntimeError(f"no se pudieron leer los pods de {app}: {r.stderr.strip()[:200]}")
    out = []
    for p in json.loads(r.stdout).get("items", []):
        cs = p.get("status", {}).get("containerStatuses", []) or []
        out.append({"pod": p["metadata"]["name"], "fase": p.get("status", {}).get("phase"),
                    "listo": bool(cs) and all(c.get("ready") for c in cs),
                    "borrandose": bool(p["metadata"].get("deletionTimestamp")),
                    "cpu_m": peticion_cpu_pod_m(p),
                    "reinicios": sum(int(c.get("restartCount", 0)) for c in cs),
                    "terminado": next((c.get("state", {}).get("terminated", {}).get("reason")
                                       for c in cs if c.get("state", {}).get("terminated")),
                                      None)})
    return out


def crear(kubeconfig: Path, replicas: int, cpu_por_replica_m: int, ligero: bool = False) -> None:
    r = kubectl(kubeconfig, "apply", "-f", "-",
                entrada=json.dumps(manifiesto(replicas, cpu_por_replica_m, ligero)))
    if r.returncode != 0:
        raise RuntimeError(f"no se pudo crear {NAMESPACE}/{NOMBRE}: {r.stderr.strip()[:300]}")


def esperar_listo(kubeconfig: Path, replicas: int, max_s: float = 180) -> list[dict]:
    """Espera a que las `replicas` estén Running y listas. Si alguna se queda Pending, el
    dimensionado está mal: excepción."""
    limite = time.monotonic() + max_s
    ps = []
    while time.monotonic() < limite:
        ps = [p for p in pods(kubeconfig) if not p["borrandose"]]
        if len(ps) == replicas and all(p["fase"] == "Running" and p["listo"] for p in ps):
            return ps
        time.sleep(3)
    raise RuntimeError(f"{NOMBRE} no quedó listo en {max_s:g} s: {ps}")


def borrar(kubeconfig: Path, max_s: float = 120) -> dict:
    """Borra el Deployment y espera a que no quede ningún pod. Idempotente."""
    r = kubectl(kubeconfig, "-n", NAMESPACE, "delete", "deployment", NOMBRE,
                "--ignore-not-found", "--wait=false")
    if r.returncode != 0:
        raise RuntimeError(f"no se pudo borrar {NAMESPACE}/{NOMBRE}: {r.stderr.strip()[:300]}")
    borrado = bool(r.stdout.strip())
    limite = time.monotonic() + max_s
    ps = pods(kubeconfig)
    while ps and time.monotonic() < limite:
        time.sleep(2)
        ps = pods(kubeconfig)
    return {"habia_deployment": borrado, "pods_restantes": ps}


def existe_deployment(kubeconfig: Path) -> bool:
    r = kubectl(kubeconfig, "-n", NAMESPACE, "get", "deployment", NOMBRE, "--ignore-not-found",
                "-o", "name")
    if r.returncode != 0:
        raise RuntimeError(f"no se pudo consultar {NAMESPACE}/{NOMBRE}: {r.stderr.strip()[:200]}")
    return bool(r.stdout.strip())


# ============================================================
# Batch que quema CPU: Job telemetry-compactor (averías 13 y 14, 07-12-2026)
# ============================================================

def manifiesto_job(workers, cpu_peticion_m: int, cpu_limite_m: int | None, deadline_s: int, *,
                   imagen: str | None = None, env: dict | None = None,
                   mem_peticion_mi: int = MEMORIA_JOB_PETICION_MI,
                   mem_limite_mi: int | None = MEMORIA_JOB_LIMITE_MI) -> dict:
    """`workers`: número de procesos o "auto". `cpu_limite_m=None`: sin límite de CPU.
    Averías de RAM (19 y 20, 08-12-2026): `imagen` (la 1.5.0), variables extra en `env`
    (`CACHE_MB`) y la memoria pedida y límite (`mem_limite_mi=None`: sin límite de memoria)."""
    etiquetas = {"app": JOB, "app.kubernetes.io/name": JOB,
                 "app.kubernetes.io/part-of": "telemetry-pipeline",
                 "app.kubernetes.io/component": "batch"}
    limites = {"memory": f"{mem_limite_mi}Mi"} if mem_limite_mi else {}
    if cpu_limite_m:
        limites["cpu"] = f"{cpu_limite_m}m"
    variables = [{"name": "WORKERS", "value": str(workers)}]
    variables += [{"name": k, "value": str(v)} for k, v in (env or {}).items()]
    contenedor = {
        "name": CONTENEDOR_JOB, "image": imagen or IMAGEN_JOB, "imagePullPolicy": "IfNotPresent",
        "env": variables,
        "resources": {"requests": {"cpu": f"{cpu_peticion_m}m",
                                   "memory": f"{mem_peticion_mi}Mi"},
                      **({"limits": limites} if limites else {})},
    }
    return {
        "apiVersion": "batch/v1", "kind": "Job",
        "metadata": {"name": JOB, "namespace": NAMESPACE, "labels": etiquetas},
        "spec": {
            "backoffLimit": 0,
            "activeDeadlineSeconds": int(deadline_s),
            "ttlSecondsAfterFinished": TTL_JOB_TERMINADO_S,
            "template": {
                "metadata": {"labels": etiquetas},
                "spec": {"restartPolicy": "Never", "priorityClassName": PRIORIDAD_BATCH,
                         "terminationGracePeriodSeconds": GRACIA_JOB_S,
                         "containers": [contenedor]},
            },
        },
    }


def crear_job(kubeconfig: Path, workers, cpu_peticion_m: int, cpu_limite_m: int | None,
              deadline_s: int, **extra) -> None:
    """`extra`: los argumentos con nombre de `manifiesto_job` (imagen, env, memoria)."""
    m = manifiesto_job(workers, cpu_peticion_m, cpu_limite_m, deadline_s, **extra)
    r = kubectl(kubeconfig, "create", "-f", "-", entrada=json.dumps(m))
    if r.returncode != 0:
        raise RuntimeError(f"no se pudo crear el Job {NAMESPACE}/{JOB}: {r.stderr.strip()[:300]}")


def estado_job(kubeconfig: Path) -> dict:
    """¿Existe el Job, está en marcha y con qué pods? Nunca lanza excepción.
    Cada lectura se reintenta (`LECTURA_INTENTOS`): el 07-12-2026 un `kubectl` a fog falló con «TLS
    handshake timeout» durante una congelación y la avería salió «no presente» estando en marcha."""
    r = _leer(kubeconfig, "-n", NAMESPACE, "get", "job", JOB, "--ignore-not-found", "-o", "json",
              intentos=LECTURA_INTENTOS)
    if r.returncode != 0:
        return {"error": (r.stderr or "").strip()[:200]}
    if not r.stdout.strip():
        return {"existe": False, "pods": []}
    job = json.loads(r.stdout)
    st = job.get("status", {})
    condiciones = {c.get("type"): c.get("status") for c in st.get("conditions", []) or []}
    try:
        ps = pods(kubeconfig, JOB, intentos=LECTURA_INTENTOS)
    except RuntimeError as e:
        return {"error": str(e)[:200]}
    return {"existe": True, "activos": int(st.get("active", 0) or 0),
            "terminado": condiciones.get("Complete") == "True" or condiciones.get("Failed") == "True",
            "condiciones": condiciones, "inicio": st.get("startTime"),
            "borrandose": bool(job["metadata"].get("deletionTimestamp")), "pods": ps}


def job_corriendo(e: dict) -> bool:
    """En marcha = el Job existe, no ha terminado y tiene un pod Running (no borrándose)."""
    return (e.get("existe") is True and not e.get("terminado") and not e.get("borrandose")
            and any(p["fase"] == "Running" and not p["borrandose"] for p in e.get("pods", [])))


def esperar_job_corriendo(kubeconfig: Path, max_s: float = 120) -> dict:
    """Espera a que el pod del Job esté Running. Si no llega (Pending por falta de sitio,
    imagen que no baja…), excepción: quien llama lo deshace."""
    limite = time.monotonic() + max_s
    e = {}
    while time.monotonic() < limite:
        e = estado_job(kubeconfig)
        if job_corriendo(e):
            return e
        if e.get("terminado"):
            break
        time.sleep(2)
    raise RuntimeError(f"el Job {JOB} no llegó a estar en marcha en {max_s:g} s: {e}")


def borrar_job(kubeconfig: Path, max_s: float = 90) -> dict:
    """Borra el Job y espera a que no quede ningún pod suyo. Idempotente."""
    r = kubectl(kubeconfig, "-n", NAMESPACE, "delete", "job", JOB, "--ignore-not-found",
                "--cascade=background", "--wait=false")
    if r.returncode != 0:
        raise RuntimeError(f"no se pudo borrar el Job {NAMESPACE}/{JOB}: {r.stderr.strip()[:300]}")
    habia = bool(r.stdout.strip())
    limite = time.monotonic() + max_s
    # Leer los pods es una lectura: se reintenta y un fallo no corta la espera hasta el plazo
    # (08-12-2026: con fog sin memoria, el borrado entró y la lectura siguiente dio «TLS handshake
    # timeout»). Si al vencer el plazo sigue sin poder leerse, se lanza la excepción: la retirada
    # no está comprobada.
    while True:
        try:
            ps = pods(kubeconfig, JOB, intentos=LECTURA_INTENTOS)
        except RuntimeError:
            if time.monotonic() >= limite:
                raise
            ps = None
        if ps == [] or time.monotonic() >= limite:
            break
        time.sleep(2)
    return {"habia_job": habia, "pods_restantes": ps}
