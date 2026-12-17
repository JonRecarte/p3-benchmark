"""Salud del testbed antes y después de cada run (paso 4). Solo LEE Prometheus.

Adaptado del portón de P0 (`evaluation/salud_nodo.py` y `run_experiment.wait_healthy_baseline`,
commit f82abb9), con los MISMOS umbrales. Lo que cambia respecto a P0:
  · No se miran las 10 señales de los guardrails A01/A02: eran del orquestador de P0.
  · En su lugar se exige el EMPLAZAMIENTO CANÓNICO de la aplicación: cada Deployment de
    `p0-app` en su cluster, con las réplicas previstas y todas disponibles. Si no, el run
    empezaría con la aplicación en otro estado y no sería comparable.
    Excepción (15-12-2026, avería 56): si la condición previa deja más réplicas, la avería las
    declara (`replicas_preparadas`) y el portón de ANTES exige esas; el de después, las canónicas.

TRES COMPROBACIONES
  porton(escenario)             los 4 clusters arriba + nodo del escenario sano + QoS basal +
                                emplazamiento canónico, durante 4 lecturas sanas SEGUIDAS cada
                                15 s (1 min). Máx. 16. Se usa antes y después de cada run.
  esperar_linea_base(escenario) QoS de la sonda del escenario >= 0,999 durante 12 lecturas
                                seguidas cada 15 s (3 min). Máx. 60 lecturas (15 min).
  clusters_arriba(desde_s)      DURANTE el run, antes de cada pregunta y al final: ¿ha caído algún
                                cluster desde la comprobación anterior? Si sí, el run se anula.
                                Con `tolerados` ({cluster: s}), en ese cluster «caído» es ese
                                tiempo sin lecturas buenas en vez de un minuto (ver abajo).

LOS 4 CLUSTERS ARRIBA (decidido el 04-12-2026). El 04-12-2026 el host de cloud cayó a las 13:20 y
el portón, que solo miraba el cluster del escenario, no lo vio: dos campañas enteras corrieron
con una avería real que nadie había inyectado. Un cluster está ARRIBA si Prometheus lee todos sus
scrapes (todos los jobs presentes y en up=1) y su nodo está Ready:
  · edge, fog, cloud: node-exporter, kube-state-metrics y kubelet-cadvisor (los p0-remote-*).
  · management (sus series no llevan la etiqueta `cluster`): apiserver, kubelet, node-exporter,
    kube-state-metrics y cloudprober. Que Prometheus responda ya dice que el host vive.
  · Kepler queda fuera: no es fiable y que caiga no significa que el cluster esté caído.
  En el portón cuenta el valor de ahora (aguanta lecturas malas sueltas: pide 4 sanas seguidas).
  Durante el run cuenta CAÍDO un minuto entero sin ninguna lectura buena de algún scrape, en
  cualquier momento desde la comprobación anterior (así un fallo de scrape suelto no anula el run).
  HUECO TOLERADO POR LA AVERÍA (decidido por el autor el 07-12-2026). En 12–14 es la propia avería
  la que deja a fog sin métricas: la VM no recibe su CPU y sus scrapes fallan (s12 run_001 del
  07-12: cAdvisor de fog ~75–135 s sin lecturas buenas, run anulado sin que fog cayera). La avería
  declara `HUECO_METRICAS_TOLERADO_S = {"fog": 180}` y, tras la inyección, en ese cluster «caído»
  pasa a ser 180 s sin ninguna lectura buena. Un hueco de más de un minuto que no llega queda
  registrado («huecos_tolerados» en la evidencia y una línea en el diario). Los demás clusters y
  los portones de antes y después no cambian. Una caída de verdad (s14 del 07-12: fog sin datos
  desde las 19:16 y sin ping) se sigue viendo.
  SCRAPES CORTADOS POR LA AVERÍA (decidido por el autor el 10-12-2026, averías 50–52). En 50
  (fog aislado de la red) y 51 (fog reiniciándose) la avería ES el cluster caído, y en 52 (la
  monitorización de fog caída) corta a propósito node-exporter y kube-state-metrics de fog durante
  todo el run: ningún hueco tolerado finito sirve. La avería declara `SCRAPES_CORTADOS`
  ({cluster: "todos" | (jobs…)}) y, tras la inyección, esos scrapes no se comprueban; los demás
  sí (en 52, cAdvisor de fog; en todas, edge, cloud y management). Un cluster sin ningún scrape
  que exigir no se comprueba. El motor hace una comprobación más JUSTO ANTES de inyectar (sin
  cortar nada) para que lo anterior a la inyección se vigile entero. Los portones de antes y
  después no cambian: la retirada de esas averías espera a que fog vuelva.
  MANAGEMENT DURANTE EL RUN (opción A, decidida el 04-12-2026): en el portón de antes y de
  después se exigen sus 5 jobs; DURANTE el run solo node-exporter, kube-state-metrics y
  cloudprober. Medido en la campaña s2 del 04-12-2026 (17:29–18:02): la carga de s2, cuyo
  generador corre en management, lleva su CPU del ~75 % al 96–98 % (load1 30–38); la lectura del
  apiserver pasa de ~1 s a 5–10 s y cae en up=0. Los 29 fallos de apiserver y kubelet de esa
  tarde cayeron TODOS dentro de las ventanas con s2 activa (0 en la campaña sin avería), mientras
  node-exporter, kube-state-metrics y cloudprober de management no fallaron ninguno: management no
  estaba caído. Con los 5 jobs, run_003 de s2 se anuló por eso.

PIEZAS PERMANENTES DE LAS AVERÍAS 33 Y 40–42 (decidido por el autor el 10-12-2026: la pasarela
TLS entra en el portón). En el portón (antes y después de cada run) se exigen además:
  · la pasarela TLS (`tls-gateway`) en fog con su réplica disponible (EMPLAZAMIENTO);
  · la sonda TLS de cloudprober (`SONDAS_PORTON`) con la misma QoS basal que la sonda del
    escenario (≥ 0,99), aunque el escenario declare otra sonda;
  · el registro de fuentes externo (management, fuera de Kubernetes; el target 0.5.x valida contra
    él cada `source_id`) contestando a /health en `REGISTRO_TIMEOUT_S` (en pausa no contesta).
    Es la única lectura que no va a Prometheus (el registro no se recoge). Propuesta mía del
    10-12-2026, a revisar por el autor.
  La línea base y la comprobación durante el run no cambian.

Fail-closed: una señal crítica sin dato cuenta como mala (como en P0). Única excepción: el
swap-out, que node-exporter no siempre expone.
"""
from __future__ import annotations

import json
import math
import os
import time
import urllib.parse
import urllib.request

import testbed

PROMETHEUS_URL = os.environ.get("P3_PROMETHEUS_URL", testbed.URL_PROMETHEUS)

# --- umbrales de P0 (salud_nodo.py), sin cambios salvo el swap usado
UMBRAL_CPU_PCT = 45
UMBRAL_CPU_SISTEMA_PCT = 25
UMBRAL_SWAP_IN_PAGS = 200
UMBRAL_SWAP_OUT_PAGS = 200
# Swap USADO: 1200 MB (opción C, decidida por el autor el 08-12-2026; en P0, 900). Las averías de
# RAM dejan en el swap de fog un residuo frío que solo vuelve cuando se toca (medido: 718–722 MB
# durante s16 y s17 con swap-in de 0–2,7 páginas/s y sonda al 100 %), y vaciarlo con `swapoff`
# dejaría a fog con ~433 MiB disponibles (`scenarios/vaciar_swap.py`). Lo que indica que el nodo
# sufre es el swap-in y el swap-out, que siguen con los umbrales de P0.
UMBRAL_SWAP_MB = 1200
UMBRAL_QOS = 0.99
MUESTRAS = 4
PASO_S = 15
INTENTOS_PORTON = MUESTRAS * 4

# --- línea base de P0 (run_experiment.py y qos_health_signal), sin cambios
UMBRAL_QOS_LINEA_BASE = 0.999
SOSTENIDAS = 12
INTENTOS_LINEA_BASE = 60

# --- emplazamiento canónico de la aplicación (CLAUDE.md §4)
APP_NAMESPACE = "p0-app"
EMPLAZAMIENTO = {                       # deployment -> (cluster, réplicas previstas)
    "http-workload-client": ("edge", 1),
    "http-workload-target": ("fog", 1),
    "http-workload-client-cloud": ("cloud", 1),     # segundo client, 0.2.1 (06-12-2026)
    "tls-gateway": ("fog", 1),                       # pasarela TLS (avería 33; portón 10-12-2026)
}
# Sondas que el portón exige además de la del escenario (10-12-2026; ver el docstring)
SONDAS_PORTON = ("tls_gateway_fog_health",)
# Registro de fuentes externo (averías 40–42; ver el docstring)
REGISTRO_URL = os.environ.get("P3_REGISTRO_FUENTES_URL", testbed.URL_REGISTRO_FUENTES) + "/health"
REGISTRO_TIMEOUT_S = 3.0

# --- los 4 clusters arriba (04-12-2026; ver el docstring)
JOBS_MIEMBRO = ("p0-remote-node-exporter", "p0-remote-kube-state-metrics",
                "p0-remote-kubelet-cadvisor")
JOBS_MANAGEMENT = ("apiserver", "kubelet", "node-exporter", "kube-state-metrics", "cloudprober")
CLUSTERS = {"edge": JOBS_MIEMBRO, "fog": JOBS_MIEMBRO, "cloud": JOBS_MIEMBRO,
            "management": JOBS_MANAGEMENT}
# Durante el run, management sin apiserver ni kubelet (opción A, 04-12-2026; ver el docstring)
JOBS_MANAGEMENT_DURANTE_RUN = ("node-exporter", "kube-state-metrics", "cloudprober")
CLUSTERS_DURANTE_RUN = {**CLUSTERS, "management": JOBS_MANAGEMENT_DURANTE_RUN}
VENTANA_CAIDA_S = 60          # durante el run: caído = este tiempo entero sin ninguna lectura buena
PASO_SUBCONSULTA_S = 15
REINTENTO_CLUSTERS_S = 5      # si la comprobación del run falla, se repite una vez tras esto


# ---------------------------------------------------------------------------- consultas

def prom_query(query: str, timeout: float = 15) -> float | None:
    """Consulta instantánea: primer valor como float, o None si no hay serie."""
    url = f"{PROMETHEUS_URL}/api/v1/query?{urllib.parse.urlencode({'query': query})}"
    with urllib.request.urlopen(url, timeout=timeout) as r:
        resultado = json.load(r)["data"]["result"]
    return float(resultado[0]["value"][1]) if resultado else None


def _ne(metrica: str, cluster: str, extra: str = "") -> str:
    return f'{metrica}{{job="p0-remote-node-exporter",cluster="{cluster}"{extra}}}'


def consultas_nodo(cluster: str) -> dict:
    cpu_idle = f'count(node_cpu_seconds_total{{cluster="{cluster}",mode="idle"}})'
    return {
        "cpu": (f'100 * sum(rate(node_cpu_seconds_total{{cluster="{cluster}",'
                f'mode!~"idle|iowait"}}[1m])) / {cpu_idle}'),
        "cpu_sistema": (f'100 * sum(rate(node_cpu_seconds_total{{cluster="{cluster}",'
                        f'mode="system"}}[1m])) / {cpu_idle}'),
        "swap_total_mb": f'{_ne("node_memory_SwapTotal_bytes", cluster)} / 1024 / 1024',
        "swap_mb": (f'({_ne("node_memory_SwapTotal_bytes", cluster)} - '
                    f'{_ne("node_memory_SwapFree_bytes", cluster)}) / 1024 / 1024'),
        "swap_in": f'rate({_ne("node_vmstat_pswpin", cluster)}[1m])',
        "swap_out": f'rate({_ne("node_vmstat_pswpout", cluster)}[1m])',
    }


def consulta_qos(sonda: str) -> str:
    """La misma QoS que P0: éxito de la sonda de cloudprober en el último minuto."""
    return f'sum(rate(success{{probe="{sonda}"}}[1m])) / sum(rate(total{{probe="{sonda}"}}[1m]))'


def consultas_emplazamiento() -> dict:
    out = {}
    for dep, (cluster, _) in EMPLAZAMIENTO.items():
        sel = f'namespace="{APP_NAMESPACE}",deployment="{dep}",cluster="{cluster}"'
        out[dep] = {
            "previstas": f'max(kube_deployment_spec_replicas{{{sel}}})',
            "disponibles": f'max(kube_deployment_status_replicas_available{{{sel}}})',
        }
    return out


def _sel_cluster(cluster: str) -> str:
    """Las series de management no llevan la etiqueta `cluster`: se seleccionan con cluster=""."""
    return 'cluster=""' if cluster == "management" else f'cluster="{cluster}"'


def _sel_scrapes(cluster: str, jobs: tuple | None = None) -> str:
    return f'{_sel_cluster(cluster)},job=~"{"|".join(jobs or CLUSTERS[cluster])}"'


def consultas_clusters() -> dict:
    """Portón: ¿cada cluster está arriba AHORA?"""
    return {c: {
        "scrapes": f"min(up{{{_sel_scrapes(c)}}})",
        "jobs": f"count(count by (job) (up{{{_sel_scrapes(c)}}}))",
        "nodo_ready": (f'min(kube_node_status_condition{{{_sel_cluster(c)},'
                       f'condition="Ready",status="true"}})'),
    } for c in CLUSTERS}


def validar_cortados(cortados: dict | None) -> None:
    """`SCRAPES_CORTADOS` de una avería: {cluster: "todos" | (jobs…)}, con clusters y jobs que
    existan. Un nombre mal escrito no cortaría nada (y anularía el run): mejor fallar al leerlo."""
    for c, k in (cortados or {}).items():
        if c not in CLUSTERS_DURANTE_RUN:
            raise ValueError(f"SCRAPES_CORTADOS: cluster desconocido {c!r}")
        if k == "todos":
            continue
        if isinstance(k, str) or not k:
            raise ValueError(f"SCRAPES_CORTADOS[{c!r}]: «todos» o una lista de jobs, no {k!r}")
        malos = [j for j in k if j not in CLUSTERS_DURANTE_RUN[c]]
        if malos:
            raise ValueError(f"SCRAPES_CORTADOS[{c!r}]: jobs desconocidos {malos}")


def jobs_durante_run(cortados: dict | None = None) -> dict:
    """CLUSTERS_DURANTE_RUN sin los scrapes que la avería corta a propósito (ver el docstring).
    Un cluster que se queda sin ningún scrape que exigir desaparece de la comprobación."""
    validar_cortados(cortados)
    out = {}
    for c, jobs in CLUSTERS_DURANTE_RUN.items():
        k = (cortados or {}).get(c)
        if k == "todos":
            continue
        if k:
            jobs = tuple(j for j in jobs if j not in set(k))
        if jobs:
            out[c] = jobs
    return out


def ventana_clusters_s(desde_s: float) -> int:
    return max(VENTANA_CAIDA_S, int(math.ceil(desde_s)))


def _sin_lecturas(sel: str, caida_s: int, w: int) -> str:
    """1 si en los últimos `w` s ningún scrape pasó `caida_s` s sin ninguna lectura buena."""
    return (f"min(min_over_time(max_over_time(up{{{sel}}}[{caida_s}s])"
            f"[{w}s:{PASO_SUBCONSULTA_S}s]))")


def consultas_clusters_desde(desde_s: float, tolerados: dict | None = None,
                             cortados: dict | None = None) -> dict:
    """Durante el run: ¿algún scrape pasó un minuto entero sin ninguna lectura buena en los
    últimos `desde_s` segundos? (0 = sí: el cluster cayó). En los clusters de `tolerados`
    ({cluster: s}) cuenta ese tiempo en vez de un minuto, y «scrapes_1min» dice si hubo un hueco
    de más de un minuto (solo para registrarlo). Los scrapes de `cortados` no se consultan."""
    tolerados = tolerados or {}
    out = {}
    for c, jobs in jobs_durante_run(cortados).items():
        sel = _sel_scrapes(c, jobs)
        caida = int(tolerados.get(c, VENTANA_CAIDA_S))
        q = {"scrapes": _sin_lecturas(sel, caida, max(caida, int(math.ceil(desde_s)))),
             "jobs": f"count(count by (job) (up{{{sel}}}))"}
        if c in tolerados:
            q["scrapes_1min"] = _sin_lecturas(sel, VENTANA_CAIDA_S, ventana_clusters_s(desde_s))
        out[c] = q
    return out


def huecos_tolerados(valores: dict, tolerados: dict | None = None) -> list[str]:
    """Clusters de `tolerados` con un hueco de más de un minuto que no llega a contar como caída."""
    return [c for c in (tolerados or {})
            if (valores.get(c, {}).get("scrapes") or 0) >= 1
            and valores.get(c, {}).get("scrapes_1min") is not None
            and valores[c]["scrapes_1min"] < 1]


def problemas_clusters(valores: dict, durante_run: bool = False,
                       tolerados: dict | None = None,
                       cortados: dict | None = None) -> list[tuple[str, str]]:
    """(cluster, problema) de una lectura de los 4 clusters. Lista vacía = todos arriba.
    `cortados` (solo durante el run): scrapes que la avería corta a propósito; no cuentan."""
    tolerados = tolerados or {}
    p = []
    for c, jobs in (jobs_durante_run(cortados) if durante_run else CLUSTERS).items():
        v = valores.get(c, {})
        s = v.get("scrapes")
        if s is None:
            p.append((c, f"{c} CAÍDO: sin dato de sus scrapes"))
        elif s < 1:
            if not durante_run:
                que = "algún scrape en up=0"
            elif c in tolerados:
                que = (f"algún scrape pasó {int(tolerados[c])} s sin ninguna lectura buena "
                       "(hueco tolerado por la avería superado)")
            else:
                que = "algún scrape pasó un minuto sin ninguna lectura buena"
            p.append((c, f"{c} CAÍDO: {que}"))
        n = v.get("jobs")
        if n is None or n < len(jobs):
            p.append((c, f"{c}: {'SIN DATO' if n is None else f'{n:.0f}'}/{len(jobs)} scrapes "
                         "presentes en Prometheus"))
        if "nodo_ready" in v:
            r = v["nodo_ready"]
            if r is None or r < 1:
                p.append((c, f"{c}: nodo " + ("SIN DATO de Ready" if r is None else "no Ready")))
    return p


# ---------------------------------------------------------------------------- la salud

def registro_responde(url: str = REGISTRO_URL, timeout: float = REGISTRO_TIMEOUT_S) -> bool:
    """¿Contesta el registro de fuentes a /health con 200? Nunca lanza."""
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:
            return r.status == 200
    except Exception:
        return False


def _sonda(escenario) -> str | None:
    return getattr(escenario, "SONDA", None) or getattr(escenario, "PROBE", None)


class Salud:
    """Implementa el contrato de motor/piezas.py. `consulta` y `dormir` se pueden sustituir
    en las pruebas para no tocar Prometheus ni esperar de verdad."""

    def __init__(self, consulta=None, dormir=None, paso_s: float = PASO_S, registro=None):
        self._consulta = consulta or prom_query
        self._dormir = dormir or time.sleep
        self._registro = registro or registro_responde
        self.paso_s = paso_s

    def _registro_ok(self) -> bool:
        try:
            return bool(self._registro())
        except Exception:
            return False

    def _leer(self, q: str):
        try:
            return self._consulta(q)
        except Exception:
            return None                   # sin dato: lo decide la evaluación (fail-closed)

    # ---- una lectura completa
    def _leer_todas(self, consultas: dict) -> dict:
        return {c: {k: self._leer(q) for k, q in qs.items()} for c, qs in consultas.items()}

    def leer_muestra(self, cluster: str, sonda: str | None) -> dict:
        m = {"cluster": cluster,
             "clusters": self._leer_todas(consultas_clusters()),
             "nodo": {k: self._leer(q) for k, q in consultas_nodo(cluster).items()},
             "qos": self._leer(consulta_qos(sonda)) if sonda else None,
             "qos_porton": {s: self._leer(consulta_qos(s)) for s in SONDAS_PORTON if s != sonda},
             "registro_fuentes": self._registro_ok(),
             "emplazamiento": {dep: {k: self._leer(q) for k, q in qs.items()}
                               for dep, qs in consultas_emplazamiento().items()}}
        return m

    @staticmethod
    def evaluar(m: dict, exigir_qos: bool, replicas: dict | None = None) -> list[str]:
        """Problemas de una lectura. Lista vacía = sana. `replicas`: {deployment: n} que cambian
        las previstas de EMPLAZAMIENTO (condición previa de la avería, ver `porton`)."""
        p = [texto for _, texto in problemas_clusters(m["clusters"])]
        c, n = m["cluster"], m["nodo"]
        if n["cpu"] is None:
            p.append(f"{c} CPU=SIN DATO")
        elif n["cpu"] > UMBRAL_CPU_PCT:
            p.append(f"{c} CPU={n['cpu']:.1f}% > {UMBRAL_CPU_PCT}%")
        if n["cpu_sistema"] is None:
            p.append(f"{c} CPU de sistema=SIN DATO")
        elif n["cpu_sistema"] > UMBRAL_CPU_SISTEMA_PCT:
            p.append(f"{c} CPU de sistema={n['cpu_sistema']:.1f}% > {UMBRAL_CPU_SISTEMA_PCT}%")
        total = n["swap_total_mb"]
        if total is None:
            p.append(f"{c} swap=SIN DATO")
        elif total > 0:
            if n["swap_mb"] is None:
                p.append(f"{c} swap usado=SIN DATO")
            elif n["swap_mb"] > UMBRAL_SWAP_MB:
                p.append(f"{c} swap usado={n['swap_mb']:.0f} MB > {UMBRAL_SWAP_MB} MB")
            if n["swap_in"] is None:
                p.append(f"{c} swap-in=SIN DATO")
            elif n["swap_in"] > UMBRAL_SWAP_IN_PAGS:
                p.append(f"{c} swap-in={n['swap_in']:.0f} pág/s > {UMBRAL_SWAP_IN_PAGS}")
            if n["swap_out"] is not None and n["swap_out"] > UMBRAL_SWAP_OUT_PAGS:
                p.append(f"{c} swap-out={n['swap_out']:.0f} pág/s > {UMBRAL_SWAP_OUT_PAGS}")
        if exigir_qos:
            if m["qos"] is None:
                p.append("QoS=SIN DATO")
            elif m["qos"] < UMBRAL_QOS:
                p.append(f"QoS={m['qos']:.3f} < {UMBRAL_QOS}")
        for s, v in (m.get("qos_porton") or {}).items():
            if v is None:
                p.append(f"QoS de {s}=SIN DATO")
            elif v < UMBRAL_QOS:
                p.append(f"QoS de {s}={v:.3f} < {UMBRAL_QOS}")
        if m.get("registro_fuentes") is False:
            p.append("el registro de fuentes no contesta")
        for dep, (cl, previstas) in EMPLAZAMIENTO.items():
            previstas = (replicas or {}).get(dep, previstas)
            e = m["emplazamiento"][dep]
            if e["previstas"] is None:
                p.append(f"{dep} no aparece en {cl}")
            elif e["previstas"] != previstas:
                p.append(f"{dep} en {cl} tiene {e['previstas']:.0f} réplicas (previstas {previstas})")
            elif e["disponibles"] is None or e["disponibles"] < previstas:
                disp = "SIN DATO" if e["disponibles"] is None else f"{e['disponibles']:.0f}"
                p.append(f"{dep} en {cl}: {disp}/{previstas} disponibles")
        return p

    @staticmethod
    def resumen(m: dict) -> str:
        def f(v):
            return "NA" if v is None else f"{v:.0f}"
        n = m["nodo"]
        caidos = sorted({c for c, _ in problemas_clusters(m["clusters"])})
        arriba = len(CLUSTERS) - len(caidos)
        swap = "deshabilitado" if n["swap_total_mb"] == 0 else f"{f(n['swap_mb'])}MB"
        txt = (f"clusters={arriba}/{len(CLUSTERS)}"
               + (f" (mal: {','.join(caidos)})" if caidos else "") + " · "
               f"{m['cluster']}: CPU={f(n['cpu'])}% sys={f(n['cpu_sistema'])}% swap={swap} "
               f"in={f(n['swap_in'])}p/s out={f(n['swap_out'])}p/s")
        if m["qos"] is not None:
            txt += f" QoS={m['qos']:.3f}"
        for s, v in (m.get("qos_porton") or {}).items():
            txt += f" {s}={'NA' if v is None else f'{v:.3f}'}"
        if "registro_fuentes" in m:
            txt += f" registro={'ok' if m['registro_fuentes'] else 'MAL'}"
        disp = [f"{f(e['disponibles'])}/{f(e['previstas'])}" for e in m["emplazamiento"].values()]
        return txt + f" app={','.join(disp)}"

    # ---- contrato del motor
    def porton(self, escenario, log, replicas: dict | None = None) -> tuple[bool, dict]:
        """`replicas` (15-12-2026, avería 56): {deployment: n} con el que la condición previa deja
        la aplicación. Se exigen EXACTAMENTE esas, y solo en el portón de ANTES del run; el de
        después va sin él y vuelve a exigir las canónicas, así una retirada a medias no pasa."""
        ajenos = set(replicas or {}) - set(EMPLAZAMIENTO)
        if ajenos:
            raise ValueError(f"réplicas de la condición previa: deployments desconocidos {ajenos}")
        cluster, sonda = escenario.CLUSTER, _sonda(escenario)
        log(f"   portón: los {len(CLUSTERS)} clusters arriba ({', '.join(CLUSTERS)}) + "
            f"{cluster} (CPU<{UMBRAL_CPU_PCT}% · sistema<{UMBRAL_CPU_SISTEMA_PCT}% · "
            f"swap<{UMBRAL_SWAP_MB}MB · swap-in<{UMBRAL_SWAP_IN_PAGS}p/s"
            + (f" · QoS>={UMBRAL_QOS}" if sonda else "") + " · app en su sitio · "
            + " · ".join(f"{s}>={UMBRAL_QOS}" for s in SONDAS_PORTON) + " · registro de fuentes"
            + (f" · réplicas de la condición previa {replicas}" if replicas else "") + "), "
            f"{MUESTRAS} lecturas sanas seguidas cada {self.paso_s:g} s")
        seguidas, lecturas, ultimos = 0, [], []
        for i in range(INTENTOS_PORTON):
            m = self.leer_muestra(cluster, sonda)
            problemas = self.evaluar(m, exigir_qos=bool(sonda), replicas=replicas)
            lecturas.append({"lectura": i + 1, "t": time.time(), **m, "problemas": problemas})
            log(f"   lectura {i + 1}: {self.resumen(m)} -> "
                + ("sana" if not problemas else "MALA: " + "; ".join(problemas)))
            if problemas:
                ultimos, seguidas = problemas, 0
            else:
                seguidas += 1
                if seguidas >= MUESTRAS:
                    return True, {"ok": True, "lecturas": lecturas}
            if i < INTENTOS_PORTON - 1:
                self._dormir(self.paso_s)
        return False, {"ok": False, "problemas": ultimos or ["no se alcanzó estabilidad"],
                       "lecturas": lecturas}

    def esperar_linea_base(self, escenario, log) -> tuple[bool, dict]:
        sonda = _sonda(escenario)
        if not sonda:
            log("   el escenario no declara sonda: no hay línea base de QoS que esperar")
            return True, {"ok": True, "motivo": "sin sonda"}
        q = consulta_qos(sonda)
        log(f"   línea base: {sonda} QoS>={UMBRAL_QOS_LINEA_BASE} durante {SOSTENIDAS} lecturas "
            f"seguidas cada {self.paso_s:g} s (máx. {INTENTOS_LINEA_BASE})")
        seguidas, valores = 0, []
        for i in range(INTENTOS_LINEA_BASE):
            v = self._leer(q)
            valores.append(v)
            if v is not None and v >= UMBRAL_QOS_LINEA_BASE:
                seguidas += 1
                if seguidas >= SOSTENIDAS:
                    log(f"   línea base sana ({i + 1} lecturas)")
                    return True, {"ok": True, "sonda": sonda, "valores": valores}
            else:
                if seguidas:
                    log(f"   QoS={v} rompe la racha ({seguidas}/{SOSTENIDAS}); se reinicia")
                seguidas = 0
            if i < INTENTOS_LINEA_BASE - 1:
                self._dormir(self.paso_s)
        return False, {"ok": False, "sonda": sonda, "valores": valores}

    def clusters_arriba(self, desde_s: float, log, tolerados: dict | None = None,
                        cortados: dict | None = None) -> tuple[bool, dict]:
        """Durante el run: ¿ha caído algún cluster en los últimos `desde_s` segundos (desde la
        comprobación anterior)? Si la respuesta es mala, se repite UNA vez tras
        REINTENTO_CLUSTERS_S, para que un error suelto de Prometheus no anule el run; una caída
        de verdad sigue en la ventana y vuelve a salir. `tolerados` ({cluster: s}): hueco de
        métricas que la avería provoca en ese cluster y que no cuenta como caída (ver arriba).
        `cortados` ({cluster: "todos" | (jobs…)}): scrapes que la avería corta a propósito y que
        no se comprueban (SCRAPES_CORTADOS, ver arriba)."""
        tolerados = dict(tolerados or {})
        cortados = {c: (k if k == "todos" else list(k)) for c, k in (cortados or {}).items()}
        validar_cortados(cortados)
        if cortados:
            log("   sin contar los scrapes que corta la avería: " + "; ".join(
                f"{c} {'todos' if k == 'todos' else ', '.join(k)}" for c, k in cortados.items()))
        intentos = []
        for intento in (1, 2):
            extra = REINTENTO_CLUSTERS_S if intento == 2 else 0
            ventana = ventana_clusters_s(desde_s + extra)
            valores = self._leer_todas(consultas_clusters_desde(desde_s + extra, tolerados,
                                                                cortados))
            problemas = [t for _, t in problemas_clusters(valores, durante_run=True,
                                                          tolerados=tolerados,
                                                          cortados=cortados)]
            intentos.append({"t": time.time(), "ventana_s": ventana, "valores": valores,
                             "problemas": problemas})
            if not problemas:
                huecos = huecos_tolerados(valores, tolerados)
                for c in huecos:
                    log(f"   {c}: hueco de métricas de más de un minuto, tolerado por la avería "
                        f"(cuenta como caído a los {int(tolerados[c])} s)")
                log(f"   {len(CLUSTERS)} clusters arriba (últimos {ventana} s)")
                ev = {"ok": True, "intentos": intentos}
                if tolerados:
                    ev["tolerados"] = tolerados
                    ev["huecos_tolerados"] = huecos
                if cortados:
                    ev["cortados"] = cortados
                return True, ev
            if intento == 1:
                log(f"   clusters: {'; '.join(problemas)} · se repite en {REINTENTO_CLUSTERS_S:g} s")
                self._dormir(REINTENTO_CLUSTERS_S)
        log(f"   CLUSTER CAÍDO: {'; '.join(problemas)}")
        ev = {"ok": False, "problemas": problemas, "intentos": intentos}
        if cortados:
            ev["cortados"] = cortados
        return False, ev
