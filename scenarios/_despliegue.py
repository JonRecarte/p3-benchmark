#!/usr/bin/env python3
"""
Pieza COMÚN: cambios en el Deployment del target por Karmada (07-12-2026, averías 10 y 11;
memoria e historial de versiones el 08-12-2026, averías 15, 16 y 17; volumen propio,
almacenamiento temporal y pods expulsados el 08-12-2026, averías 21–25; sondas, `nodeSelector`
y Service el 09-12-2026, averías 26–32; canónica 0.4.0 y versiones 0.4.x el 09-12-2026,
averías 33–39; canónica 0.5.0 y versiones 0.5.x el 10-12-2026, averías 40–42; réplicas y
versión 0.5.8 el 15-12-2026, averías 55 y 56).

QUÉ HACE
  · Avería 10: baja el límite de CPU del target.
  · Avería 11: despliega la versión 0.5.3 del target (defectuosa a propósito: bucle de CPU,
    workloads/http-workload-target-0.5.3/README.md; antes la 0.4.3, la 0.3.3, la 0.2.6 y la 0.2.2).
  · Avería 15: baja el límite (y la petición) de memoria del target.
  · Avería 16: despliega la versión 0.5.2 (fuga de memoria por petición; antes la 0.4.2, la 0.3.2
    y la 0.2.5).
  · Avería 17: no despliega nada; necesita que la revisión ANTERIOR del Deployment en fog sea la
    0.4.0 (`asegurar_historial()`; antes la 0.3.0 y la 0.2.4) y reinicia el pod al retirarse
    (`reiniciar_pods()`).
  · Avería 22: despliega la versión 0.5.1 (traza de peticiones sin rotar que llena `/data`).
  · Avería 25: baja el límite (y la petición) de almacenamiento temporal (`ephemeral-storage`);
    el kubelet expulsa los pods (`expulsados()`, `borrar_expulsados()`).
  · Averías 26–29: despliegan las versiones 0.5.4–0.5.7 (defectuosas a propósito; el README de
    cada una en workloads/; antes las 0.4.4–0.4.7 y las 0.3.4–0.3.7).
  · Averías 40 y 41: no cambian el Deployment; exigen el estado canónico antes de inyectar.
  · Averías 34, 37, 38 y 39: no cambian el Deployment; exigen el estado canónico antes de inyectar
    y leen los pods (`pods_target()`: ID del contenedor y último código de salida).
  · Avería 30: un release solo de configuración cambia la ruta de la liveness (`liveness_ruta`).
  · Avería 31: cambia el `targetPort` del SERVICE del target (`parchear_servicio()`), que Karmada
    también propaga a fog (la misma PropagationPolicy).
  · Avería 32: pone un `nodeSelector` que ningún nodo cumple: el pod nuevo queda en Pending.
  · Avería 55: despliega la versión 0.5.8 (gasta varias veces más CPU por petición y responde
    igual de bien).
  · Avería 56: deja el target con más réplicas de las canónicas (`escalar()`).
  Todas son un CAMBIO DE CONFIGURACIÓN como lo haría una persona o un pipeline: se hace en el
  plano de control de Karmada (`kubectl patch` sobre el Deployment de `p0-app` en Karmada), que lo
  propaga a fog por la PropagationPolicy `http-workload-target-policy`. Fog crea un ReplicaSet
  nuevo y hace un rolling update; con 1 réplica, maxSurge 25 % → 1 y maxUnavailable 25 % → 0:
  primero arranca el pod nuevo y después se borra el viejo, sin corte.

ESTADO CANÓNICO (CLAUDE.md §4): imagen 0.5.0 desde el 10-12-2026 (averías 40–42: la 0.4.0 más la
validación de cada `source_id` contra el registro de fuentes externo, `SOURCE_REGISTRY_URL` en el
manifiesto; la 0.4.0 es la 0.3.0 —registro de eventos en el volumen propio, D1 de 21–25— más la
admisión de workers, W3 de 33–39), límite de CPU 320m, límite de memoria 80Mi y petición 64Mi,
almacenamiento temporal 256Mi de límite y 64Mi de petición, y el volumen propio (PVC
`http-workload-target-data`, manifests/target-data/) montado en `/data`. Desde el 09-12-2026
(averías 26–32) también: liveness en `/health`, readiness en `/ready`, sin `nodeSelector`, y el
Service con `targetPort` 8080 en Karmada y en fog (`estado()` lo lee salvo con `servicio=False`).
Desde el 15-12-2026 (averías 53–57) también: 1 réplica (`REPLICAS_CANONICAS`). La revisión anterior en
fog es la 0.4.0 (misma plantilla). `restaurar()` lo deja así SIEMPRE, cambie lo que cambie la
avería: es idempotente y sirve de higiene. Antes: 0.2.1 (hasta el 08-12-2026), 0.2.4 (08-12-2026),
0.3.0 (08-12-2026 a 09-12-2026, con la 0.2.4 como anterior) y 0.4.0 (09-12-2026 a 10-12-2026, con
la 0.3.0 como anterior).
El PVC NO lo propaga Karmada: existe en cada cluster miembro, con su PV local
(manifests/target-data/pvc.yaml y pv-<cluster>.yaml).

RASTRO (aceptado, como el de las versiones 0.1.0 y 0.2.0, que ya están en fog): cada cambio sube
la revisión del Deployment y deja un ReplicaSet viejo con 0 réplicas. Al restaurar, Kubernetes
reutiliza el ReplicaSet de la plantilla canónica (mismo pod-template-hash).

SIN CADUCIDAD PROPIA: a diferencia del generador (`t_max_s`) o del Job (`activeDeadlineSeconds`),
un cambio de configuración no se deshace solo si el motor muere de golpe. Lo deshace el `revert()`
del motor (también al recibir SIGTERM) o, en el peor caso, la higiene del run siguiente. Igual que
la ocupación de s4 y s5.
"""

import json
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import _batch as batch
import _demanda as dem
import testbed

KUBE_KARMADA = dem.KUBE_DIR / "karmada.yaml"
KUBE_FOG = dem.KUBECONFIG_FOG
NAMESPACE = dem.NAMESPACE
DEPLOYMENT = dem.WORKLOAD
CONTENEDOR = "http-workload-target"

_REPO = f"{testbed.REGISTRO_IMAGENES}/p0-http-workload-target"
# Desde el 10-12-2026 (averías 40–42): canónica 0.5.0 y las defectuosas portadas encima (0.5.k =
# 0.4.k + la validación de fuentes). Antes (09-12-2026, W3 de 33–39): 0.4.0 y 0.4.k. Hashes en
# CLAUDE.md §4.
IMAGEN_SANA = f"{_REPO}:0.5.0"          # canónica: 0.4.0 + validación de fuentes (/admin/sources)
IMAGEN_ANTERIOR = f"{_REPO}:0.4.0"      # sha256:33127c7e…, anterior a la canónica (ruta de la 17)
IMAGEN_DEFECTUOSA = f"{_REPO}:0.5.3"    # avería 11 (0.5.0 + el bucle de la 0.2.6)
IMAGEN_FUGA = f"{_REPO}:0.5.2"          # avería 16 (0.5.0 + la fuga de la 0.2.5)
IMAGEN_TRAZA = f"{_REPO}:0.5.1"         # avería 22 (traza de peticiones sin rotar)
IMAGEN_CAIDA = f"{_REPO}:0.5.4"         # avería 26: sale con código 1 a los ~30 s de arrancar
IMAGEN_ESCRITOR = f"{_REPO}:0.5.5"      # avería 27: el proceso escritor del almacén muere en bucle
IMAGEN_ERRORES = f"{_REPO}:0.5.6"       # avería 28: 500 en ~20 % de las peticiones, todas las rutas
IMAGEN_CUELGUE = f"{_REPO}:0.5.7"       # avería 29: POST /data se cuelga; /health y /ready bien
IMAGEN_GASTO = f"{_REPO}:0.5.8"         # avería 55: varias veces más CPU por petición, misma QoS
REPLICAS_CANONICAS = 1
CPU_LIMITE_CANONICO_M = 320
MEM_LIMITE_CANONICO_MI = 80
MEM_PETICION_CANONICA_MI = 64
EFIMERO_LIMITE_CANONICO_MI = 256        # caché de 48 MB en /tmp + logs del contenedor (≤ 50 MiB)
EFIMERO_PETICION_CANONICA_MI = 64
VOLUMEN_DATOS = "data"
PVC_DATOS = "http-workload-target-data"
MONTAJE_DATOS = "/data"
PUERTO = 8080                           # puerto del contenedor y del Service (port = targetPort)
LIVENESS_CANONICA = "/health"
READINESS_CANONICA = "/ready"
SERVICIO = DEPLOYMENT

KUBECTL_INTENTOS = 3
KUBECTL_TIMEOUT_S = 30


def _kubectl(kubeconfig: Path, *args: str, entrada: str | None = None):
    """Reintenta: con management saturado un kubectl ha llegado a pasar de 20 s (06-12-2026)."""
    r = None
    for intento in range(KUBECTL_INTENTOS):
        if intento:
            time.sleep(2)
        r = dem.kubectl(kubeconfig, *args, timeout=KUBECTL_TIMEOUT_S, entrada=entrada)
        if r.returncode == 0:
            return r
    return r


# ============================================================
# Lecturas
# ============================================================

def _plantilla(dep: dict) -> dict:
    """Imagen, límite de CPU (milicores), límite y petición de memoria y de almacenamiento
    temporal (MiB) del contenedor del target en una plantilla, si monta el volumen propio
    (`datos`: el PVC `PVC_DATOS` en `MONTAJE_DATOS`), las rutas de sus sondas y el
    `nodeSelector` del pod ({} si no tiene)."""
    spec = dep.get("spec", {}).get("template", {}).get("spec", {})
    vols = {v.get("name"): v for v in spec.get("volumes") or []}
    sel = dict(spec.get("nodeSelector") or {})
    for c in spec.get("containers", []):
        if c.get("name") == CONTENEDOR:
            res = c.get("resources", {})
            lim, req = res.get("limits", {}), res.get("requests", {})
            mem = lambda d, k: batch.mem_mi(d[k]) if d.get(k) else None  # noqa: E731
            datos = any(m.get("mountPath") == MONTAJE_DATOS
                        and ((vols.get(m.get("name")) or {}).get("persistentVolumeClaim") or {})
                        .get("claimName") == PVC_DATOS
                        for m in c.get("volumeMounts") or [])
            ruta = lambda k: ((c.get(k) or {}).get("httpGet") or {}).get("path")  # noqa: E731
            return {"imagen": c.get("image"),
                    "cpu_limite_m": batch.cpu_m(lim["cpu"]) if lim.get("cpu") else None,
                    "mem_limite_mi": mem(lim, "memory"), "mem_peticion_mi": mem(req, "memory"),
                    "efimero_limite_mi": mem(lim, "ephemeral-storage"),
                    "efimero_peticion_mi": mem(req, "ephemeral-storage"), "datos": datos,
                    "liveness_ruta": ruta("livenessProbe"), "readiness_ruta": ruta("readinessProbe"),
                    "node_selector": sel}
    return {"imagen": None, "cpu_limite_m": None, "mem_limite_mi": None, "mem_peticion_mi": None,
            "efimero_limite_mi": None, "efimero_peticion_mi": None, "datos": False,
            "liveness_ruta": None, "readiness_ruta": None, "node_selector": sel}


def leer_deployment(kubeconfig: Path) -> dict:
    r = _kubectl(kubeconfig, "-n", NAMESPACE, "get", "deployment", DEPLOYMENT, "-o", "json")
    if r.returncode != 0:
        return {"error": (r.stderr or "").strip()[:200]}
    dep = json.loads(r.stdout)
    st = dep.get("status", {})
    return {**_plantilla(dep),
            "generation": dep["metadata"].get("generation"),
            "observada": st.get("observedGeneration"),
            "revision": dep["metadata"].get("annotations", {}).get("deployment.kubernetes.io/revision"),
            "replicas": dep.get("spec", {}).get("replicas"),
            "actualizadas": st.get("updatedReplicas", 0), "listas": st.get("readyReplicas", 0),
            "disponibles": st.get("availableReplicas", 0)}


def pods_target() -> list[dict]:
    """Pods del target en fog (también los que se están borrando y los terminados, p. ej.
    expulsados), con su plantilla."""
    r = _kubectl(KUBE_FOG, "-n", NAMESPACE, "get", "pods", "-l", f"app={DEPLOYMENT}", "-o", "json")
    if r.returncode != 0:
        raise RuntimeError(f"no se pudieron leer los pods del target: {r.stderr.strip()[:200]}")
    out = []
    for p in json.loads(r.stdout).get("items", []):
        cs = p.get("status", {}).get("containerStatuses", []) or []
        fin = [c.get("lastState", {}).get("terminated", {}) for c in cs]
        espera = [c.get("state", {}).get("waiting", {}).get("reason") for c in cs]
        st = p.get("status", {})
        plan = next((c for c in st.get("conditions") or [] if c.get("type") == "PodScheduled"), {})
        out.append({"pod": p["metadata"]["name"], "fase": st.get("phase"),
                    # Failed + Evicted = expulsado por el kubelet (avería 25)
                    "motivo": st.get("reason"), "mensaje": (st.get("message") or "")[:160] or None,
                    "listo": bool(cs) and all(c.get("ready") for c in cs),
                    "borrandose": bool(p["metadata"].get("deletionTimestamp")),
                    "reinicios": sum(int(c.get("restartCount", 0)) for c in cs),
                    # por qué terminó el contenedor la última vez (OOMKilled, Error…) y cuándo
                    "ultimo_fin": next((f.get("reason") for f in fin if f), None),
                    "ultimo_fin_t": next((f.get("finishedAt") for f in fin if f), None),
                    "esperando": next((x for x in espera if x), None),
                    # averías 38 y 39: el contenedor en el nodo y con qué código salió la última vez
                    # (139 = SIGSEGV, 137 = SIGKILL, 1 = error)
                    "contenedor": next((c.get("containerID") for c in cs if c.get("containerID")),
                                       None),
                    "ultimo_codigo": next((f.get("exitCode") for f in fin if f), None),
                    # Pending sin nodo (avería 32): el motivo del planificador
                    "no_planificado": ((plan.get("message") or plan.get("reason") or "")[:200]
                                       or None) if plan.get("status") == "False" else None,
                    **_plantilla({"spec": {"template": {"spec": p.get("spec", {})}}})})
    return out


def leer_servicio(kubeconfig: Path) -> dict:
    """Puerto, `targetPort` (número o nombre, tal cual) y selector del Service del target."""
    r = _kubectl(kubeconfig, "-n", NAMESPACE, "get", "service", SERVICIO, "-o", "json")
    if r.returncode != 0:
        return {"error": (r.stderr or "").strip()[:200]}
    spec = json.loads(r.stdout).get("spec", {})
    ps = [x for x in spec.get("ports") or [] if x.get("port") == PUERTO]
    return {"puerto": ps[0].get("port") if ps else None,
            "target_port": ps[0].get("targetPort") if ps else None,
            "selector": spec.get("selector") or {}}


def estado(servicio: bool = True) -> dict:
    """Karmada (lo deseado), fog (lo propagado), los pods (lo que corre) y, salvo con
    `servicio=False`, el Service en Karmada y en fog. Nunca lanza.
    Las lecturas van en paralelo: el motor la llama antes de cada pregunta y con management
    saturado cada kubectl cuesta 1–3 s (medido en s4 el 04-12-2026). Las esperas de un rolling
    update (`esperar`, `esperar_en_vigor`) no leen el Service."""
    def pods():
        try:
            return pods_target()
        except RuntimeError as e:
            return [{"error": str(e)}]
    with ThreadPoolExecutor(max_workers=5) as ex:
        fk = ex.submit(leer_deployment, KUBE_KARMADA)
        ff = ex.submit(leer_deployment, KUBE_FOG)
        fp = ex.submit(pods)
        fs = ({c: ex.submit(leer_servicio, k) for c, k in (("karmada", KUBE_KARMADA),
                                                          ("fog", KUBE_FOG))}
              if servicio else None)
        e = {"karmada": fk.result(), "fog": ff.result(), "pods": fp.result()}
        if fs is not None:
            e["servicio"] = {c: f.result() for c, f in fs.items()}
        return e


# Fases de un pod terminado. Un pod del target (restartPolicy Always) solo termina si el kubelet lo
# para: al EXPULSARLO por almacenamiento temporal queda «Failed/Evicted» o, si el contenedor sale
# limpio con el SIGTERM, «Succeeded/Completed» (s25 con 32Mi, 08-12-2026: 4 y 6 de 10).
FASES_TERMINADAS = ("Failed", "Succeeded")


def vivo(p: dict) -> bool:
    """Pod leído, que no se está borrando y no ha terminado (Failed/Succeeded: p. ej. expulsado)."""
    return "error" not in p and not p.get("borrandose") and p.get("fase") not in FASES_TERMINADAS


def coincide(e: dict, imagen: str, cpu_limite_m: int, mem_limite_mi: float = MEM_LIMITE_CANONICO_MI,
             mem_peticion_mi: float = MEM_PETICION_CANONICA_MI, *,
             efimero_limite_mi: float = EFIMERO_LIMITE_CANONICO_MI,
             efimero_peticion_mi: float = EFIMERO_PETICION_CANONICA_MI,
             datos: bool = True, liveness_ruta: str = LIVENESS_CANONICA,
             readiness_ruta: str = READINESS_CANONICA, node_selector: dict | None = None,
             replicas: int | None = None) -> dict:
    """¿Está el target con esa imagen y esos recursos (memoria, almacenamiento temporal, volumen
    propio, rutas de las sondas y `nodeSelector`; por defecto, los canónicos)? No mira el Service
    (`servicio_coincide`). Desglosado por capas:
      · `en_vigor`: Karmada y fog tienen esa plantilla (fog ya la ha procesado) y TODOS los pods
        vivos (`vivo()`) la llevan. Es la configuración que manda, esté o no lista: un pod que la
        liveness reinicia sigue siendo de esa plantilla.
      · `ok`: además, el despliegue ha terminado (réplicas = actualizadas = listas = disponibles)
        y todos los pods vivos están Running y listos.
    Con `replicas`, `replicas_ok` dice si Karmada y fog piden ese número, y `ok` exige además que
    haya exactamente esos pods vivos. NO cuenta en `en_vigor` (la plantilla): quien escala el
    target no cambia la versión ni la configuración que define la avería. Sin `replicas` no se
    juzga (`replicas_ok` True)."""
    k, f, ps = e["karmada"], e["fog"], e["pods"]

    def igual(x):
        return (x.get("imagen") == imagen and x.get("cpu_limite_m") == cpu_limite_m
                and x.get("mem_limite_mi") == mem_limite_mi
                and x.get("mem_peticion_mi") == mem_peticion_mi
                and x.get("efimero_limite_mi") == efimero_limite_mi
                and x.get("efimero_peticion_mi") == efimero_peticion_mi
                and bool(x.get("datos")) == datos
                and x.get("liveness_ruta") == liveness_ruta
                and x.get("readiness_ruta") == readiness_ruta
                and (x.get("node_selector") or {}) == (node_selector or {}))
    error_pods = any("error" in p for p in ps)
    vivos = [p for p in ps if vivo(p)]
    karmada = "error" not in k and igual(k)
    fog = "error" not in f and igual(f) and f.get("observada") == f.get("generation")
    pods = bool(vivos) and not error_pods and all(igual(p) for p in vivos)
    fog_listo = fog and (f.get("replicas") == f.get("actualizadas") == f.get("listas")
                         == f.get("disponibles"))
    pods_listos = pods and all(p["fase"] == "Running" and p["listo"] for p in vivos)
    replicas_ok = replicas is None or (k.get("replicas") == replicas == f.get("replicas"))
    ok = (karmada and fog_listo and pods_listos and replicas_ok
          and (replicas is None or len(vivos) == replicas))
    return {"en_vigor": karmada and fog and pods, "ok": ok,
            "karmada": karmada, "fog": fog, "pods": pods, "fog_listo": fog_listo,
            "pods_listos": pods_listos, "replicas_ok": replicas_ok,
            "replicas": {"karmada": k.get("replicas"), "fog": f.get("replicas"),
                         "pods_vivos": len(vivos)},
            "pods_viejos_borrandose": sum(1 for p in ps if p.get("borrandose")),
            "pods_terminados": sum(1 for p in ps if p.get("fase") in FASES_TERMINADAS)}


def servicio_coincide(e: dict, target_port=PUERTO) -> dict:
    """¿Lleva el Service del target ese `targetPort` en Karmada y en fog (`en_vigor`)? Si `e` no
    trae el Service (`estado(servicio=False)`), no se juzga: `leido` False y todo True."""
    s = e.get("servicio")
    if s is None:
        return {"leido": False, "karmada": True, "fog": True, "en_vigor": True}
    k, f = s.get("karmada") or {}, s.get("fog") or {}

    def igual(x):
        return "error" not in x and x.get("puerto") == PUERTO and x.get("target_port") == target_port
    return {"leido": True, "karmada": igual(k), "fog": igual(f), "en_vigor": igual(k) and igual(f),
            "target_port": {"karmada": k.get("target_port"), "fog": f.get("target_port")}}


def en_canonico(e: dict) -> dict:
    """`coincide()` con la plantilla canónica y sus réplicas (solo en `ok`) y, si `e` trae el
    Service, su `targetPort` canónico en Karmada y en fog (cuenta en `en_vigor` y en `ok`; detalle
    en `servicio`)."""
    c = coincide(e, IMAGEN_SANA, CPU_LIMITE_CANONICO_M, replicas=REPLICAS_CANONICAS)
    s = servicio_coincide(e)
    return {**c, "en_vigor": c["en_vigor"] and s["en_vigor"], "ok": c["ok"] and s["en_vigor"],
            "servicio": s}


def expulsados(e: dict) -> list[dict]:
    """Pods del target terminados (Failed o Succeeded: `FASES_TERMINADAS`) en un `estado()`."""
    return [{k: p.get(k) for k in ("pod", "fase", "motivo", "mensaje", "borrandose")}
            for p in e.get("pods", []) if p.get("fase") in FASES_TERMINADAS]


# ============================================================
# Cambios (TOCAN EL TESTBED)
# ============================================================

def cantidad_mem(mi: float) -> str:
    """80 -> '80Mi' · 39.5 -> '40448Ki' (Kubernetes no admite decimales en Mi)."""
    return f"{int(mi)}Mi" if float(mi).is_integer() else f"{int(round(mi * 1024))}Ki"


def parchear(imagen: str | None = None, cpu_limite_m: int | None = None,
             mem_limite_mi: float | None = None, mem_peticion_mi: float | None = None,
             efimero_limite_mi: float | None = None, efimero_peticion_mi: float | None = None,
             datos: bool = False, liveness_ruta: str | None = None,
             readiness_ruta: str | None = None, node_selector: dict | None = None,
             replicas: int | None = None) -> dict:
    """Cambia la imagen, los recursos, las rutas de las sondas, el `nodeSelector` y/o las réplicas
    del target en Karmada (strategic merge). Lo que es None no se toca. `datos=True` añade el volumen propio
    (no lo quita nunca: el merge de listas va por nombre y ruta). Las sondas se mezclan campo a
    campo: solo cambia la ruta. `node_selector={}` lo QUITA (null en el parche)."""
    cont = {"name": CONTENEDOR}
    if imagen:
        cont["image"] = imagen
    lim, req = {}, {}
    if cpu_limite_m:
        lim["cpu"] = f"{int(cpu_limite_m)}m"
    if mem_limite_mi:
        lim["memory"] = cantidad_mem(mem_limite_mi)
    if mem_peticion_mi:
        req["memory"] = cantidad_mem(mem_peticion_mi)
    if efimero_limite_mi:
        lim["ephemeral-storage"] = cantidad_mem(efimero_limite_mi)
    if efimero_peticion_mi:
        req["ephemeral-storage"] = cantidad_mem(efimero_peticion_mi)
    if lim or req:
        cont["resources"] = {**({"limits": lim} if lim else {}),
                             **({"requests": req} if req else {})}
    if liveness_ruta:
        cont["livenessProbe"] = {"httpGet": {"path": liveness_ruta, "port": PUERTO}}
    if readiness_ruta:
        cont["readinessProbe"] = {"httpGet": {"path": readiness_ruta, "port": PUERTO}}
    spec = {"containers": [cont]}
    if node_selector is not None:
        spec["nodeSelector"] = dict(node_selector) or None
    if datos:
        cont["volumeMounts"] = [{"name": VOLUMEN_DATOS, "mountPath": MONTAJE_DATOS}]
        spec["volumes"] = [{"name": VOLUMEN_DATOS, "persistentVolumeClaim": {"claimName": PVC_DATOS}}]
    parche = {"spec": {"template": {"spec": spec}}}
    if replicas is not None:
        parche["spec"]["replicas"] = int(replicas)
    r = _kubectl(KUBE_KARMADA, "-n", NAMESPACE, "patch", "deployment", DEPLOYMENT,
                 "--type=strategic", "-p", json.dumps(parche))
    if r.returncode != 0:
        raise RuntimeError(f"no se pudo parchear el target en Karmada: {r.stderr.strip()[:300]}")
    return {"t": dem.ahora_iso(), "parche": parche, "salida": r.stdout.strip()}


def parchear_servicio(target_port) -> dict:
    """Cambia el `targetPort` del Service del target en Karmada, que lo propaga a fog (strategic
    merge: la lista de puertos se mezcla por `port`)."""
    parche = {"spec": {"ports": [{"port": PUERTO, "targetPort": target_port}]}}
    r = _kubectl(KUBE_KARMADA, "-n", NAMESPACE, "patch", "service", SERVICIO,
                 "--type=strategic", "-p", json.dumps(parche))
    if r.returncode != 0:
        raise RuntimeError(f"no se pudo parchear el Service del target en Karmada: "
                           f"{r.stderr.strip()[:300]}")
    return {"t": dem.ahora_iso(), "parche": parche, "salida": r.stdout.strip()}


def esperar_servicio(target_port, max_s: float = 120, cada_s: float = 3) -> dict:
    """Espera a que el Service lleve ese `targetPort` en Karmada y en fog. No lanza."""
    t0 = time.monotonic()
    s = {"en_vigor": False}
    while time.monotonic() - t0 < max_s:
        s = servicio_coincide({"servicio": {"karmada": leer_servicio(KUBE_KARMADA),
                                            "fog": leer_servicio(KUBE_FOG)}}, target_port)
        if s["en_vigor"]:
            return {"ok": True, "tardo_s": round(time.monotonic() - t0, 1), "servicio": s}
        time.sleep(cada_s)
    return {"ok": False, "tardo_s": round(time.monotonic() - t0, 1), "servicio": s}


def esperar_en_vigor(comprobar, max_s: float = 240, cada_s: float = 3) -> dict:
    """Espera a que `comprobar(estado)` (un `coincide()`) dé `en_vigor` sin pods viejos
    borrándose. NO exige que los pods estén listos: sirve para las averías que los tumban en
    bucle (26, 30; la 25 tiene la suya). No lanza."""
    t0 = time.monotonic()
    e, c = {}, {"en_vigor": False}
    while time.monotonic() - t0 < max_s:
        e = estado(servicio=False)
        c = comprobar(e)
        if c["en_vigor"] and c.get("pods_viejos_borrandose", 0) == 0:
            return {"ok": True, "tardo_s": round(time.monotonic() - t0, 1), "coincide": c, "estado": e}
        time.sleep(cada_s)
    return {"ok": False, "tardo_s": round(time.monotonic() - t0, 1), "coincide": c, "estado": e}


def esperar(imagen: str, cpu_limite_m: int, max_s: float = 240, cada_s: float = 3, *,
            mem_limite_mi: float = MEM_LIMITE_CANONICO_MI,
            mem_peticion_mi: float = MEM_PETICION_CANONICA_MI,
            efimero_limite_mi: float = EFIMERO_LIMITE_CANONICO_MI,
            efimero_peticion_mi: float = EFIMERO_PETICION_CANONICA_MI,
            datos: bool = True, liveness_ruta: str = LIVENESS_CANONICA,
            readiness_ruta: str = READINESS_CANONICA, node_selector: dict | None = None,
            replicas: int | None = None) -> dict:
    """Espera a que el rolling update termine en fog con esa plantilla (y, si se piden, esas
    réplicas): Karmada, fog y todos los pods vivos coinciden y no queda ningún pod viejo
    borrándose. Devuelve el estado final con
    `ok` y lo que tardó; no lanza excepción (decide quien llama). No mira el Service."""
    t0 = time.monotonic()
    e, c = {}, {"ok": False}
    while time.monotonic() - t0 < max_s:
        e = estado(servicio=False)
        c = coincide(e, imagen, cpu_limite_m, mem_limite_mi, mem_peticion_mi,
                     efimero_limite_mi=efimero_limite_mi, efimero_peticion_mi=efimero_peticion_mi,
                     datos=datos, liveness_ruta=liveness_ruta, readiness_ruta=readiness_ruta,
                     node_selector=node_selector, replicas=replicas)
        if c["ok"] and c["pods_viejos_borrandose"] == 0:
            return {"ok": True, "tardo_s": round(time.monotonic() - t0, 1), "coincide": c, "estado": e}
        time.sleep(cada_s)
    return {"ok": False, "tardo_s": round(time.monotonic() - t0, 1), "coincide": c, "estado": e}


def desplegar(imagen: str | None = None, cpu_limite_m: int | None = None, max_s: float = 240, *,
              mem_limite_mi: float | None = None, mem_peticion_mi: float | None = None,
              efimero_limite_mi: float | None = None, efimero_peticion_mi: float | None = None,
              datos: bool = False, liveness_ruta: str | None = None,
              readiness_ruta: str | None = None, node_selector: dict | None = None) -> dict:
    """Parchea en Karmada y espera a que fog lo despliegue entero. Lo que no se pasa queda como
    está en Karmada."""
    antes = estado()
    actual = antes["karmada"]
    destino = {"imagen": imagen or actual.get("imagen"),
               "cpu_limite_m": int(cpu_limite_m or actual.get("cpu_limite_m")
                                   or CPU_LIMITE_CANONICO_M),
               "mem_limite_mi": mem_limite_mi or actual.get("mem_limite_mi")
               or MEM_LIMITE_CANONICO_MI,
               "mem_peticion_mi": mem_peticion_mi or actual.get("mem_peticion_mi")
               or MEM_PETICION_CANONICA_MI,
               "efimero_limite_mi": efimero_limite_mi or actual.get("efimero_limite_mi")
               or EFIMERO_LIMITE_CANONICO_MI,
               "efimero_peticion_mi": efimero_peticion_mi or actual.get("efimero_peticion_mi")
               or EFIMERO_PETICION_CANONICA_MI,
               "datos": datos or bool(actual.get("datos")),
               "liveness_ruta": liveness_ruta or actual.get("liveness_ruta") or LIVENESS_CANONICA,
               "readiness_ruta": (readiness_ruta or actual.get("readiness_ruta")
                                  or READINESS_CANONICA),
               "node_selector": (dict(actual.get("node_selector") or {}) if node_selector is None
                                 else dict(node_selector))}
    p = parchear(imagen, cpu_limite_m, mem_limite_mi, mem_peticion_mi, efimero_limite_mi,
                 efimero_peticion_mi, datos, liveness_ruta=liveness_ruta,
                 readiness_ruta=readiness_ruta, node_selector=node_selector)
    fin = esperar(destino["imagen"], destino["cpu_limite_m"], max_s=max_s,
                  mem_limite_mi=destino["mem_limite_mi"],
                  mem_peticion_mi=destino["mem_peticion_mi"],
                  efimero_limite_mi=destino["efimero_limite_mi"],
                  efimero_peticion_mi=destino["efimero_peticion_mi"], datos=destino["datos"],
                  liveness_ruta=destino["liveness_ruta"], readiness_ruta=destino["readiness_ruta"],
                  node_selector=destino["node_selector"])
    return {"antes": antes, "parche": p, "destino": destino, **fin}


CANONICO = {"imagen": IMAGEN_SANA, "cpu_limite_m": CPU_LIMITE_CANONICO_M,
            "mem_limite_mi": MEM_LIMITE_CANONICO_MI, "mem_peticion_mi": MEM_PETICION_CANONICA_MI,
            "efimero_limite_mi": EFIMERO_LIMITE_CANONICO_MI,
            "efimero_peticion_mi": EFIMERO_PETICION_CANONICA_MI, "datos": True,
            "liveness_ruta": LIVENESS_CANONICA, "readiness_ruta": READINESS_CANONICA,
            "node_selector": {}, "replicas": REPLICAS_CANONICAS}
# Lo que se compara entre revisiones (historial): la plantilla sin imagen ni CPU. Las réplicas no
# forman parte de la plantilla.
_RECURSOS = {k: v for k, v in CANONICO.items() if k not in ("imagen", "cpu_limite_m", "replicas")}


def restaurar(max_s: float = 240) -> dict:
    """Deja el target en el estado canónico (0.5.0, 320m, 80Mi/64Mi de memoria, 256Mi/64Mi de
    almacenamiento temporal, el volumen propio, sondas en /health y /ready, sin `nodeSelector`, 1
    réplica, y el Service con `targetPort` 8080). Idempotente: si ya lo está, no toca nada. Si Karmada ya
    está bien pero fog no ha terminado, solo espera. No borra los pods expulsados
    (`borrar_expulsados()`)."""
    e = estado()
    c = en_canonico(e)
    if c["ok"] and c["pods_viejos_borrandose"] == 0:
        return {"ok": True, "cambio": False, "estado": e}
    s = c["servicio"]
    karmada_ok = c["karmada"] and e["karmada"].get("replicas") == REPLICAS_CANONICAS
    parche = parchear(**CANONICO) if not karmada_ok else None
    parche_srv = parchear_servicio(PUERTO) if s["leido"] and not s["karmada"] else None
    fin = esperar(IMAGEN_SANA, CPU_LIMITE_CANONICO_M, max_s=max_s, replicas=REPLICAS_CANONICAS)
    if s["leido"] and not s["en_vigor"]:
        fs = esperar_servicio(PUERTO, max_s=max_s)
        fin = {**fin, "ok": fin["ok"] and fs["ok"], "servicio": fs}
    return {"cambio": parche is not None or parche_srv is not None, "parche": parche,
            "parche_servicio": parche_srv, **fin}


def escalar(replicas: int, max_s: float = 240) -> dict:
    """Deja el target canónico con `replicas` réplicas (avería 56): parche en Karmada y espera a
    que fog tenga exactamente esos pods listos. No cambia la plantilla, así que no crea una
    revisión. No lanza si no termina (`ok` False)."""
    p = parchear(replicas=replicas)
    return {"parche": p, "replicas": int(replicas),
            **esperar(IMAGEN_SANA, CPU_LIMITE_CANONICO_M, max_s=max_s, replicas=int(replicas))}


# ============================================================
# Historial de versiones (avería 17) y reinicio del pod
# ============================================================

def revisiones() -> list[dict]:
    """ReplicaSets del target en fog, de la revisión más nueva a la más vieja, con su plantilla.
    Es lo que enseña `kubectl rollout history` y lo que usaría `kubectl rollout undo`."""
    r = _kubectl(KUBE_FOG, "-n", NAMESPACE, "get", "replicasets", "-l", f"app={DEPLOYMENT}",
                 "-o", "json")
    if r.returncode != 0:
        raise RuntimeError(f"no se pudieron leer los ReplicaSets del target: {r.stderr.strip()[:200]}")
    out = []
    for rs in json.loads(r.stdout).get("items", []):
        rev = rs["metadata"].get("annotations", {}).get("deployment.kubernetes.io/revision")
        out.append({"replicaset": rs["metadata"]["name"], "revision": int(rev) if rev else 0,
                    "replicas": rs.get("spec", {}).get("replicas", 0), **_plantilla(rs)})
    return sorted(out, key=lambda x: -x["revision"])


def historial_ok(revs: list[dict]) -> dict:
    """¿Es la revisión actual la canónica y la ANTERIOR (`IMAGEN_ANTERIOR`, la 0.3.0) con los mismos
    recursos y el mismo volumen?"""
    def canon(x, img):
        return (x.get("imagen") == img and x.get("cpu_limite_m") == CPU_LIMITE_CANONICO_M
                and all(x.get(k) == v for k, v in _RECURSOS.items() if k != "datos")
                and bool(x.get("datos")))
    actual = revs[0] if revs else {}
    anterior = revs[1] if len(revs) > 1 else {}
    return {"ok": canon(actual, IMAGEN_SANA) and canon(anterior, IMAGEN_ANTERIOR),
            "actual": {k: actual.get(k) for k in ("revision", "imagen")},
            "anterior": {k: anterior.get(k) for k in ("revision", "imagen")}}


def asegurar_historial(max_s: float = 240) -> dict:
    """Deja la revisión anterior a la canónica en `IMAGEN_ANTERIOR` (la 0.3.0): si no lo está, la
    despliega y
    vuelve a la canónica (dos rolling updates sin corte, ~20–40 s cada uno), las dos con la
    plantilla canónica entera (recursos y volumen propio). Idempotente.
    Lo necesita la avería 17: tras una avería que despliega otra versión (11, 16, 22) o cambia
    los recursos (10, 15, 25), la revisión anterior es la de esa avería. Es también como se pasa
    el testbed de una canónica a la siguiente (0.2.4 → 0.3.0 el 08-12-2026, con el PV y el PVC ya
    creados en fog; 0.3.0 → 0.4.0 el 09-12-2026)."""
    h = historial_ok(revisiones())
    if h["ok"]:
        return {"ok": True, "cambio": False, **h}
    r1 = desplegar(IMAGEN_ANTERIOR, CPU_LIMITE_CANONICO_M, max_s=max_s, **_RECURSOS)
    if not r1["ok"]:
        restaurar(max_s=max_s)
        return {"ok": False, "cambio": True, "error": "no terminó el despliegue de la versión anterior",
                "tardo_s": r1.get("tardo_s")}
    r2 = desplegar(IMAGEN_SANA, CPU_LIMITE_CANONICO_M, max_s=max_s, **_RECURSOS)
    h2 = historial_ok(revisiones())
    return {"ok": r2["ok"] and h2["ok"], "cambio": True, "antes": h,
            "tardo_s": [r1.get("tardo_s"), r2.get("tardo_s")], **h2}


def reiniciar_pods(max_s: float = 240) -> dict:
    """Borra los pods vivos del target en fog y espera a que el Deployment vuelva a estar entero
    en el estado canónico. Hay un corte corto (1 réplica: el pod nuevo arranca después de borrar
    el viejo). Lo usa la retirada de la avería 17 para soltar la memoria que se quedó dentro."""
    vivos = [p["pod"] for p in pods_target() if vivo(p)]
    if vivos:
        r = _kubectl(KUBE_FOG, "-n", NAMESPACE, "delete", "pod", *vivos, "--wait=false")
        if r.returncode != 0:
            raise RuntimeError(f"no se pudieron borrar los pods del target: {r.stderr.strip()[:200]}")
    time.sleep(3)
    fin = esperar(IMAGEN_SANA, CPU_LIMITE_CANONICO_M, max_s=max_s)
    nuevos = [p["pod"] for p in fin["estado"].get("pods", []) if "pod" in p]
    return {"borrados": vivos, "nuevos": nuevos,
            "ok": fin["ok"] and not set(vivos) & set(nuevos), "tardo_s": fin["tardo_s"]}


def borrar_expulsados() -> dict:
    """Borra los pods del target terminados (`FASES_TERMINADAS`: expulsados por el kubelet) en fog.
    Idempotente. Nunca lanza: si no puede, `error`."""
    try:
        fallidos = [p["pod"] for p in pods_target() if p.get("fase") in FASES_TERMINADAS]
    except RuntimeError as e:
        return {"borrados": [], "error": str(e)[:200]}
    if not fallidos:
        return {"borrados": []}
    r = _kubectl(KUBE_FOG, "-n", NAMESPACE, "delete", "pod", *fallidos, "--ignore-not-found")
    if r.returncode != 0:
        return {"borrados": [], "error": (r.stderr or "").strip()[:200]}
    return {"borrados": fallidos}


if __name__ == "__main__":
    print(json.dumps({"estado": estado(), "canonico": en_canonico(estado()),
                      "historial": historial_ok(revisiones())}, ensure_ascii=False, indent=2))
