#!/usr/bin/env python3
"""
Pieza COMÚN de las averías 43–49 (grupo «Red»), 11-12-2026. Diseño aprobado por el autor el
11-12-2026 («Apruebo todas las decisiones y recomendaciones»; decisiones R1–R4, opción A en todas;
CLAUDE.md §7.1, «Averías 43–49»).

QUÉ HAY
  · `CorteNodo`: el corte de `_infra.Corte` (cadena de iptables propia en las tarjetas físicas,
    con un dead-man desacoplado que la quita sola) en CUALQUIER nodo; `_infra.Corte` solo corta en
    fog. 45 y 46 cortan en edge el tráfico con fog (y en 46 también con cloud).
  · `Cola`: una disciplina de cola (qdisc de `tc`) PROPIA en la raíz de las tarjetas físicas de un
    nodo, con el mismo tipo de dead-man. 43 y 44: `netem` (retardo) en fog. 49: `htb` (enlace
    limitado hacia fog) en cloud.
  · Lecturas: túneles de Submariner (CR Gateway), ServiceExports, ServiceImports y lo que publica
    el broker de Lighthouse (47, 48), emplazamiento en Karmada (48) y lo que se ve desde fuera
    (sondas con su latencia, clients).

LA COLA (hechos leídos el 11-12-2026, solo lectura)
  · fog, cloud y edge tienen dos tarjetas físicas (enp0s3 y enp0s8), las dos con `pfifo_fast` en
    la raíz. El `net.core.default_qdisc` del kernel es `fq_codel`: BORRAR la raíz dejaría fq_codel,
    no lo que había. Por eso quitar = `tc qdisc replace … root pfifo_fast` (sale con otro handle,
    8001: en vez de 0:, y el mismo comportamiento) y SOLO en las tarjetas cuya raíz es la nuestra
    (se reconoce por el handle propio): nunca se toca una cola ajena.
  · Los túneles de Submariner (libreswan, IPsec) salen por enp0s3: lo que entra en la cola de una
    tarjeta física ya va cifrado, con la IP del nodo de destino como destino exterior. Una cola en
    las tarjetas físicas de fog retrasa todo lo que sale de fog hacia fuera (respuestas a las
    sondas, a los clients, a los scrapes); la red interna del nodo (cni0, veth, flannel.1,
    vx-submariner) no se toca: el kubelet sigue sondeando sus pods sin retardo.
  · Ventana anti-repetición de IPsec: las SA de entrada tienen 128 (leído en fog); el reordenamiento
    que provoca el jitter de netem se mide en R34 (riesgo, no hecho).
  · `tc qdisc show` y `pgrep` no necesitan root: `estado()` va por `_nodo.leer()` (con
    reintentos). Poner y quitar van por `_nodo.sudo()` (un intento cada uno; quitar reintenta,
    no tiene efectos acumulables).
  · Mismas precauciones que el corte de `_infra.py`: primero el dead-man (comprobado con
    `kill -0`), la marca del dead-man por trozos dentro del script, búsquedas con `[x]resto`. Si
    algo falla al poner, se deshace todo y la avería no se inyecta.
"""

import json
import re
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import _control as ctl
import _demanda as dem
import _infra as infra
import _nodo as nodo

NAMESPACE = dem.NAMESPACE
NODOS = ("fog", "cloud", "edge")
IPS = {                                   # leídas el 10-12-2026 (las 4 VMs en las dos redes)
    "cloud": ("192.168.0.66", "192.168.1.11"),
    "fog": ("192.168.0.67", "192.168.1.12"),
    "edge": ("192.168.0.68", "192.168.1.13"),
}
KUBE = {c: dem.KUBE_DIR / f"{c}.yaml" for c in ("management", "cloud", "fog", "edge", "karmada")}
SUBMARINER_NS = "submariner-operator"
BROKER_NS = "submariner-k8s-broker"
SE_API = "multicluster.x-k8s.io/v1alpha1"

TC = "/usr/sbin/tc"
QDISC_CANONICA = "pfifo_fast"
LIMITE_NETEM = 10000                      # paquetes en cola (el de netem por defecto es 1000)
QUANTUM_HTB = 60000                       # evita el aviso «quantum is big» con 10gbit
LECTURA_INTENTOS = 3
LECTURA_PAUSA_S = 2

KUBECTL_TIMEOUT_S = 20


def ahora_iso() -> str:
    return dem.ahora_iso()


def kubectl(cluster: str, *args: str, timeout: int = KUBECTL_TIMEOUT_S,
            entrada: str | None = None):
    return dem.kubectl(KUBE[cluster], *args, timeout=timeout, entrada=entrada)


def _leer_json(cluster: str, *args: str, intentos: int = LECTURA_INTENTOS,
               timeout: int = KUBECTL_TIMEOUT_S):
    """`kubectl get … -o json` de solo lectura con reintentos. (dict, None) o (None, error)."""
    err = ""
    for i in range(1, intentos + 1):
        if i > 1:
            time.sleep(LECTURA_PAUSA_S)
        r = kubectl(cluster, *args, "-o", "json", timeout=timeout)
        if r.returncode == 0:
            try:
                return json.loads(r.stdout), None
            except ValueError as e:
                err = repr(e)[:200]
                continue
        err = (r.stderr or "").strip()[:200]
        if "NotFound" in err or "not found" in err:
            return None, "NotFound"
    return None, err or "sin respuesta"


# ============================================================
# Órdenes como root en cualquier nodo
# ============================================================

def sudo_leer(n: str, script: str, timeout: int = 30) -> tuple:
    """`_nodo.sudo()` para scripts SIN efectos, con reintentos (`_infra.sudo_leer` en cualquier
    nodo)."""
    r = None
    for i in range(1, infra.SUDO_LECTURA_INTENTOS + 1):
        if i > 1:
            time.sleep(infra.SUDO_LECTURA_PAUSA_S)
        r = nodo.sudo(n, script, timeout=timeout)
        if r.returncode == 0:
            return r, i
    return r, infra.SUDO_LECTURA_INTENTOS


def _validar_nodo(n: str) -> str:
    if n not in NODOS:
        raise ValueError(f"nodo no válido: {n!r}")
    return n


# ============================================================
# El corte de `_infra.Corte` en cualquier nodo (45, 46)
# ============================================================

def matar_grupos(patron: str) -> str:
    """Mata el GRUPO de cada dead-man (su `sh` y su `sleep`), como `_infra.Corte.matar_deadman()`
    (arreglado el 11-12-2026): `kill -TERM -P`, sin `--`, que el `kill` de dash no admite."""
    return (f"for p in $(pgrep -f '{patron}' 2>/dev/null); do "
            "kill -TERM -$p 2>/dev/null || kill -TERM $p 2>/dev/null; done; true")


class CorteNodo(infra.Corte):
    """`_infra.Corte` con el nodo como parámetro (en `_infra` va fijo a fog). Mismos scripts;
    cambian solo las tres órdenes que hablan con el nodo."""

    def __init__(self, nodo_: str, nombre: str, entrada: list[str], salida: list[str] | None,
                 marca: str, dir_net: str = infra.DIR_NET):
        super().__init__(nombre, entrada, salida, marca, dir_net)
        self.nodo = _validar_nodo(nodo_)

    def cortar(self, plazo_s: float = infra.PLAZO_DEADMAN_S) -> dict:
        r = nodo.sudo(self.nodo, self.script_cortar(plazo_s), timeout=40)
        salida = (r.stdout or "").strip()
        res = {"nodo": self.nodo, "codigo": r.returncode, "salida": salida[-300:],
               "error": (r.stderr or "").strip()[:200], "t": ahora_iso()}
        m = re.search(r"deadman (\d+)", salida)
        res["deadman"] = int(m.group(1)) if m else None
        m = re.search(r"tarjetas (.+)", salida)
        res["tarjetas"] = m.group(1).split() if m else []
        if r.returncode != 0 or "cortado" not in salida:
            res["deshacer"] = self.quitar()
            raise RuntimeError(f"no se pudo aplicar el corte {self.nombre} en {self.nodo}: "
                               f"{json.dumps(res)}")
        return res

    def quitar(self, intentos: int = 3) -> dict:
        return infra.insistir_quitar(self.nodo, self.script_quitar(), intentos)

    def estado(self) -> dict:
        r, n = sudo_leer(self.nodo, self.script_estado())
        if r.returncode != 0:
            return {"ok": False, "activo": False, "ausente": False, "intentos": n,
                    "error": (r.stderr or "").strip()[:200]}
        cadenas, dm = {}, []
        for linea in (r.stdout or "").splitlines():
            x = linea.split()
            if len(x) == 5 and x[0] == "C":
                cadenas[x[1]] = {"existe": x[2] == "1", "reglas": int(x[3]),
                                 "enganches": int(x[4])}
            elif x and x[0] == "DM":
                dm = [int(p) for p in x[1:] if p.isdigit()]
        esperadas = [c for _, _, c in self.enganches()]
        completas = all(cadenas.get(c, {}).get("existe") and cadenas[c]["reglas"] > 0
                        and cadenas[c]["enganches"] >= 1 for c in esperadas)
        nada = not dm and all(not cadenas.get(c, {}).get("existe")
                              and not cadenas.get(c, {}).get("enganches") for c in esperadas)
        return {"ok": len(cadenas) == len(esperadas), "activo": completas and bool(dm),
                "ausente": nada, "cadenas": cadenas, "deadman": dm, "intentos": n}


def reglas_aislar(ips: list[str]) -> tuple[list[str], list[str]]:
    """Reglas de entrada y salida que tiran todo lo que llega de / va a esas IPs por las tarjetas
    físicas (túneles de Submariner incluidos: van cifrados con la IP del nodo como destino)."""
    for ip in ips:
        if not re.fullmatch(r"\d{1,3}(\.\d{1,3}){3}", ip):
            raise ValueError(f"IP no válida: {ip!r}")
    return ([f"-i IF -s {ip} -j DROP" for ip in ips],
            [f"-o IF -d {ip} -j DROP" for ip in ips])


# ============================================================
# La cola: qdisc propio en la raíz de las tarjetas físicas, con dead-man (43, 44, 49)
# ============================================================

_HANDLE_OK = re.compile(r"[1-9a-f][0-9a-f]{0,3}")
_ORDEN_OK = re.compile(r"[A-Za-z0-9 ./:_%-]+")
_TIPO_OK = re.compile(r"[a-z_]{2,16}")


class Cola:
    """qdisc `tipo` con handle propio `handle:` en la raíz de cada tarjeta física de `nodo`.
    `ordenes` = argumentos de `tc` con `IF` = la tarjeta; la primera tiene que ser
    `qdisc replace dev IF root handle <handle>: <tipo> …`."""

    def __init__(self, nodo_: str, handle: str, tipo: str, ordenes: list[str], marca: str,
                 tc: str = TC, dir_net: str = infra.DIR_NET):
        self.nodo = _validar_nodo(nodo_)
        if not _HANDLE_OK.fullmatch(handle):
            raise ValueError(f"handle no válido: {handle!r}")
        if not _TIPO_OK.fullmatch(tipo) or tipo == QDISC_CANONICA:
            raise ValueError(f"tipo no válido: {tipo!r}")
        if not infra._MARCA_OK.fullmatch(marca):
            raise ValueError(f"marca no válida: {marca!r}")
        if not ordenes:
            raise ValueError("sin órdenes")
        for o in ordenes:
            if "IF" not in o.split() or not _ORDEN_OK.fullmatch(o) or "'" in o:
                raise ValueError(f"orden no válida (sin «IF» o con caracteres raros): {o!r}")
        if not ordenes[0].startswith(f"qdisc replace dev IF root handle {handle}: {tipo} ") \
                and ordenes[0] != f"qdisc replace dev IF root handle {handle}: {tipo}":
            raise ValueError(f"la primera orden tiene que poner la raíz {handle}: {tipo}")
        self.handle, self.tipo, self.ordenes, self.marca = handle, tipo, list(ordenes), marca
        self.tc, self.dir_net = tc, dir_net

    # --- piezas de los scripts
    def patron(self) -> str:
        return f"[{self.marca[0]}]{self.marca[1:]}"

    def _raiz_nuestra(self) -> str:
        return f'{self.tc} qdisc show dev $i 2>/dev/null | grep -q "^qdisc [a-z_]* {self.handle}: root"'

    def quitar_1l(self) -> str:
        """Devuelve a pfifo_fast la raíz de las tarjetas físicas cuya raíz es la nuestra. Una línea
        SIN comillas simples: va dentro del dead-man (que no tiene la lista de tarjetas)."""
        return (f'for d in {self.dir_net}/*; do [ -e "$d/device" ] || continue; i=${{d##*/}}; '
                f"{self._raiz_nuestra()} && {self.tc} qdisc replace dev $i root {QDISC_CANONICA}; "
                "done; true")

    def limpio_1l(self) -> str:
        """Condición de shell: se leen todas las tarjetas físicas y ninguna tiene nuestra raíz. Una
        línea SIN comillas simples."""
        return (f'{{ X=0; for d in {self.dir_net}/*; do [ -e "$d/device" ] || continue; '
                f'i=${{d##*/}}; Q=$({self.tc} qdisc show dev $i 2>/dev/null) || X=1; '
                f'case "$Q" in *" {self.handle}: root"*) X=1;; esac; done; [ $X = 0 ]; }}')

    def matar_deadman(self) -> str:
        return matar_grupos(self.patron())

    def script_poner(self, plazo_s: float) -> str:
        plazo = int(round(float(plazo_s)))
        if not 30 <= plazo <= 3600:
            raise ValueError(f"plazo del dead-man {plazo_s} fuera de [30, 3600] s")
        lineas = [
            self.quitar_1l(),
            self.matar_deadman(),
            'IFS_F=""',
            f'for d in {self.dir_net}/*; do [ -e "$d/device" ] && IFS_F="$IFS_F ${{d##*/}}"; done',
            '[ -n "$IFS_F" ] || { echo "sin tarjetas fisicas"; exit 3; }',
            f"M='{self.marca[:3]}'\"{self.marca[3:]}\"",
            f"setsid sh -c 'sleep {plazo}; "
            f"{infra.hasta_limpio(self.quitar_1l(), self.limpio_1l())}' \"$M\" "
            ">/dev/null 2>&1 </dev/null &",
            "DM=$!",
            "sleep 0.3",
            'kill -0 $DM 2>/dev/null || { echo "deadman no armado"; exit 4; }',
            'echo "deadman $DM"',
            'echo "tarjetas$IFS_F"',
            "for i in $IFS_F; do",
        ]
        for o in self.ordenes:
            lineas.append(f"  {self.tc} {' '.join('$i' if x == 'IF' else x for x in o.split())}"
                          " || exit 5")
        lineas += ["done", 'echo "puesto"']
        return "\n".join(lineas) + "\n"

    def script_quitar(self) -> str:
        return infra.quitar_y_comprobar(self.quitar_1l(), self.limpio_1l(), self.matar_deadman())

    def script_estado(self) -> str:
        """Por tarjeta física: «Q <tarjeta> <línea de la raíz>»; «DM <pids>»."""
        return (f'for d in {self.dir_net}/*; do [ -e "$d/device" ] || continue; i=${{d##*/}}; '
                f'echo "Q $i $({self.tc} qdisc show dev $i 2>/dev/null | grep -m1 " root")"; done\n'
                f'echo "DM $(pgrep -f \'{self.patron()}\' | tr \'\\n\' \' \')"\n')

    # --- órdenes en el nodo
    def poner(self, plazo_s: float) -> dict:
        r = nodo.sudo(self.nodo, self.script_poner(plazo_s), timeout=40)
        salida = (r.stdout or "").strip()
        res = {"nodo": self.nodo, "codigo": r.returncode, "salida": salida[-300:],
               "error": (r.stderr or "").strip()[:300], "t": ahora_iso()}
        m = re.search(r"deadman (\d+)", salida)
        res["deadman"] = int(m.group(1)) if m else None
        m = re.search(r"tarjetas (.+)", salida)
        res["tarjetas"] = m.group(1).split() if m else []
        if r.returncode != 0 or "puesto" not in salida:
            res["deshacer"] = self.quitar()
            raise RuntimeError(f"no se pudo poner la cola {self.handle}: en {self.nodo}: "
                               f"{json.dumps(res)}")
        return res

    def quitar(self, intentos: int = 3) -> dict:
        return infra.insistir_quitar(self.nodo, self.script_quitar(), intentos)

    def estado(self) -> dict:
        """{ok, activo, ausente, canonica, tarjetas, deadman, intentos}. Solo lectura, sin root.
        activo = nuestra raíz en TODAS las tarjetas físicas y el dead-man vivo; ausente = ni
        nuestra raíz en ninguna ni dead-man; canonica = pfifo_fast en todas."""
        r, n = nodo.leer(self.nodo, self.script_estado(), timeout=30)
        if r.returncode != 0:
            return {"ok": False, "activo": False, "ausente": False, "canonica": False,
                    "intentos": n, "error": (r.stderr or "").strip()[:200]}
        tarjetas, dm = {}, []
        for linea in (r.stdout or "").splitlines():
            x = linea.split()
            if len(x) >= 2 and x[0] == "Q":
                t = {"tipo": None, "handle": None, "detalle": ""}
                if len(x) >= 5 and x[2] == "qdisc":
                    t = {"tipo": x[3], "handle": x[4].rstrip(":"), "detalle": " ".join(x[5:])[:160]}
                tarjetas[x[1]] = t
            elif x and x[0] == "DM":
                dm = [int(p) for p in x[1:] if p.isdigit()]
        nuestras = [k for k, t in tarjetas.items()
                    if t["tipo"] == self.tipo and t["handle"] == self.handle]
        return {"ok": bool(tarjetas),
                "activo": bool(tarjetas) and len(nuestras) == len(tarjetas) and bool(dm),
                "ausente": bool(tarjetas) and not dm
                and not any(t["handle"] == self.handle for t in tarjetas.values()),
                "canonica": bool(tarjetas)
                and all(t["tipo"] == QDISC_CANONICA for t in tarjetas.values()),
                "tarjetas": tarjetas, "deadman": dm, "intentos": n}


def netem(nodo_: str, handle: str, marca: str, retardo_ms: float, variacion_ms: float = 0,
          perdida_pct: float = 0) -> Cola:
    """Retardo (y, si se pide, variación y pérdida) en todo lo que sale por las tarjetas físicas."""
    r, v, p = float(retardo_ms), float(variacion_ms), float(perdida_pct)
    if not 1 <= r <= 2000:
        raise ValueError(f"retardo_ms={r} fuera de [1, 2000]")
    if not 0 <= v <= r:
        raise ValueError(f"variacion_ms={v} fuera de [0, retardo_ms]")
    if not 0 <= p <= 50:
        raise ValueError(f"perdida_pct={p} fuera de [0, 50]")
    orden = f"qdisc replace dev IF root handle {handle}: netem limit {LIMITE_NETEM} delay {r:g}ms"
    if v:
        orden += f" {v:g}ms"
    if p:
        orden += f" loss {p:g}%"
    return Cola(nodo_, handle, "netem", [orden], marca)


def enlace_limitado(nodo_: str, handle: str, marca: str, destinos: tuple, mbit: float,
                    cola_ms: float) -> Cola:
    """htb: lo que va a `destinos` comparte una clase de `mbit` Mbit/s con una cola FIFO de
    `cola_ms` ms a ese ritmo (en bytes); el resto, a 10 Gbit/s (sin límite práctico)."""
    m, q = float(mbit), float(cola_ms)
    if not 1 <= m <= 1000:
        raise ValueError(f"mbit={m} fuera de [1, 1000]")
    if not 10 <= q <= 2000:
        raise ValueError(f"cola_ms={q} fuera de [10, 2000]")
    limite = int(m * 1e6 / 8 * q / 1000)
    hoja = format(int(handle, 16) + 1, "x")
    ordenes = [
        f"qdisc replace dev IF root handle {handle}: htb default 30",
        f"class add dev IF parent {handle}: classid {handle}:10 htb rate {m:g}mbit ceil {m:g}mbit "
        f"quantum {QUANTUM_HTB}",
        f"class add dev IF parent {handle}: classid {handle}:30 htb rate 10gbit ceil 10gbit "
        f"quantum {QUANTUM_HTB}",
        f"qdisc add dev IF parent {handle}:10 handle {hoja}: bfifo limit {limite}",
    ]
    for ip in destinos:
        if not re.fullmatch(r"\d{1,3}(\.\d{1,3}){3}", ip):
            raise ValueError(f"IP no válida: {ip!r}")
        ordenes.append(f"filter add dev IF parent {handle}: protocol ip prio 1 u32 "
                       f"match ip dst {ip}/32 flowid {handle}:10")
    return Cola(nodo_, handle, "htb", ordenes, marca)


# ============================================================
# Lecturas (solo lectura)
# ============================================================

def tuneles(cluster: str) -> dict:
    """Conexiones del gateway de Submariner de `cluster`: {cluster remoto: {estado, rtt_ms,
    mensaje}}. Nunca lanza."""
    d, err = _leer_json(cluster, "-n", SUBMARINER_NS, "get", "gateways.submariner.io")
    if d is None:
        return {"error": err}
    out = {}
    for g in d.get("items", []):
        for c in (g.get("status") or {}).get("connections") or []:
            rtt = ((c.get("latencyRTT") or {}).get("average") or "")
            m = re.fullmatch(r"([\d.]+)(ms|µs|us|s)", rtt)
            rtt_ms = None
            if m:
                f = {"ms": 1, "s": 1000, "µs": 0.001, "us": 0.001}[m.group(2)]
                rtt_ms = round(float(m.group(1)) * f, 2)
            out[(c.get("endpoint") or {}).get("cluster_id")] = {
                "estado": c.get("status"), "rtt_ms": rtt_ms,
                "mensaje": (c.get("statusMessage") or "")[:160]}
    return out


def nombres(cluster: str, recurso: str, ns: str = NAMESPACE) -> list[str] | None:
    """Nombres de `recurso` en `ns` de `cluster`; None si no se pudo leer."""
    d, err = _leer_json(cluster, "-n", ns, "get", recurso)
    if d is None:
        return [] if err == "NotFound" else None
    return sorted(x["metadata"]["name"] for x in d.get("items", []))


def service_exports(cluster: str, ns: str = NAMESPACE) -> list[str] | None:
    return nombres(cluster, "serviceexports.multicluster.x-k8s.io", ns)


def service_imports(cluster: str, ns: str = NAMESPACE) -> list[str] | None:
    return nombres(cluster, "serviceimports.multicluster.x-k8s.io", ns)


def publicado(servicio: str, ns: str = NAMESPACE) -> dict | None:
    """Lo que el broker publica de `servicio`: {cluster de origen: [IPs]} (ServiceImports por
    cluster en `submariner-k8s-broker`, en management). None si no se pudo leer."""
    d, err = _leer_json("management", "-n", BROKER_NS, "get",
                        "serviceimports.multicluster.x-k8s.io")
    if d is None:
        return None
    out = {}
    for x in d.get("items", []):
        et = x.get("metadata", {}).get("labels") or {}
        if (et.get("multicluster.kubernetes.io/service-name") == servicio
                and et.get("lighthouse.submariner.io/sourceNamespace") == ns
                and et.get("multicluster.kubernetes.io/source-cluster")):
            out.setdefault(et["multicluster.kubernetes.io/source-cluster"], []).extend(
                (x.get("spec") or {}).get("ips") or [])
    return out


def cluster_ip(cluster: str, servicio: str, ns: str = NAMESPACE) -> str | None:
    """ClusterIP actual del Service en el miembro; None si no existe o no se pudo leer."""
    d, _ = _leer_json(cluster, "-n", ns, "get", "service", servicio)
    ip = ((d or {}).get("spec") or {}).get("clusterIP")
    return ip or None


def clusterset_sano(cluster: str, servicio: str, ns: str = NAMESPACE) -> dict:
    """¿Publica el broker justo el ClusterIP vigente del Service en `cluster`, y solo desde ahí?
    (la comprobación de P0, `evaluation/common.py` `clusterset_sano`, sin fallo abierto)."""
    real = cluster_ip(cluster, servicio, ns)
    pub = publicado(servicio, ns)
    ok = real is not None and pub is not None and pub == {cluster: [real]}
    return {"ok": ok, "real": real, "publicado": pub}


def resuelve(servicio: str, ns: str = NAMESPACE) -> list | None:
    """IPs del nombre multicluster según el DNS de Lighthouse de management ([] = no existe;
    None = no contesta)."""
    try:
        return dem.resolver_a(f"{servicio}.{ns}.svc.clusterset.local", dem.ip_lighthouse())
    except Exception:
        return None


def manifiesto_service_export(servicio: str, ns: str = NAMESPACE) -> str:
    return (f"apiVersion: {SE_API}\nkind: ServiceExport\n"
            f"metadata:\n  name: {servicio}\n  namespace: {ns}\n")


def aplicar_service_export(cluster: str, servicio: str, ns: str = NAMESPACE) -> dict:
    r = kubectl(cluster, "apply", "-f", "-", entrada=manifiesto_service_export(servicio, ns),
                timeout=30)
    return {"ok": r.returncode == 0, "salida": (r.stdout or "").strip()[:200],
            "error": (r.stderr or "").strip()[:200]}


def borrar_service_export(cluster: str, servicio: str, ns: str = NAMESPACE) -> dict:
    r = kubectl(cluster, "-n", ns, "delete", "serviceexports.multicluster.x-k8s.io", servicio,
                "--ignore-not-found", "--wait=false", timeout=30)
    return {"ok": r.returncode == 0, "salida": (r.stdout or "").strip()[:200],
            "error": (r.stderr or "").strip()[:200]}


# --- lo que se ve desde fuera

def q_latencia_ms(sonda: str) -> str:
    return (f'(sum(rate(latency{{job="cloudprober",probe="{sonda}"}}[1m]))'
            f' / sum(rate(success{{job="cloudprober",probe="{sonda}"}}[1m]))) / 1000')


def sondas() -> dict:
    """QoS (la del portón) y latencia media de las dos sondas en el último minuto."""
    with ThreadPoolExecutor(max_workers=4) as ex:
        f = {s: (ex.submit(dem.prom, infra.consulta_qos(s)), ex.submit(dem.prom, q_latencia_ms(s)))
             for s in infra.SONDAS}
        out = {}
        for s, (q, l) in f.items():
            qv, lv = q.result(), l.result()
            out[s] = {"qos": None if qv is None else round(qv, 4),
                      "latencia_ms": None if lv is None else round(lv, 1)}
        return out


def registro_efecto() -> dict:
    """Sondas (QoS y latencia) y clients, según Prometheus. Nunca lanza."""
    with ThreadPoolExecutor(max_workers=2) as ex:
        s, c = ex.submit(sondas), ex.submit(ctl.metricas_clients)
        try:
            return {"sondas": s.result(), "clients": c.result()}
        except Exception as e:
            return {"error": repr(e)[:200]}


def sondas_sanas(umbral: float = infra.UMBRAL_QOS) -> dict:
    s = sondas()
    return {"ok": all(v["qos"] is not None and v["qos"] >= umbral for v in s.values()),
            "sondas": s}


def esperar(comprobar, plazo_s: float, cada_s: float = 5, dormir=None) -> dict:
    """Repite `comprobar()` (→ dict con «ok») hasta que dé ok o venza el plazo."""
    t0 = time.monotonic()
    while True:
        v = comprobar()
        t = round(time.monotonic() - t0, 1)
        if v.get("ok") or t >= plazo_s:
            return {"ok": bool(v.get("ok")), "t_s": t, "ultima": v}
        (dormir or time.sleep)(cada_s)


def estado_dir_por_defecto(clave: str) -> Path:
    return Path.home() / ".cache" / "p3" / "averias" / clave


# ============================================================
# Prueba manual común (TOCA EL TESTBED)
# ============================================================

def probar(mod, params: dict | None, base_s: int, observar_s: int, cada_s: int = 15) -> bool:
    """[preparar] → `base_s` de base → inject → `verificar_activa()` cada `cada_s` durante
    `observar_s`, juzgada con el contrato de persistencia (en las transitorias, el mismo criterio
    que el motor: los instantes cuentan desde que vuelve `inject()` y a ± margen del fin no se
    juzga) → revert y verificar_retirada (SIEMPRE). SIGTERM y SIGINT pasan a la retirada."""
    import signal
    import _ram as ram
    for s in (signal.SIGTERM, signal.SIGINT):
        signal.signal(s, ram._interrumpir)
    d = mod._d(None)
    run_id = f"s{mod.AVERIA_ID}-prueba-{time.strftime('%Y%m%d-%H%M%S')}"
    transitoria = getattr(mod, "PERSISTENCIA", "hasta_retirada") == "transitoria"
    duracion = float(mod.duracion_s(params)) if transitoria else None
    margen = max(5.0, float(getattr(mod, "MARGEN_TRANSITORIA_S", 0) or 0))
    ok = True
    try:
        if hasattr(mod, "preparar"):
            prep = mod.preparar(params)
            print(f"preparada: {json.dumps(prep, ensure_ascii=False, default=str)[:900]}",
                  flush=True)
        t0 = time.monotonic()
        while time.monotonic() - t0 < base_s:
            time.sleep(cada_s)
            print(json.dumps({"t_s": int(time.monotonic() - t0), "fase": "base",
                              **mod.lectura()}, ensure_ascii=False, default=str), flush=True)
        t_ini = time.monotonic()
        reg = mod.inject(run_id, params, d)
        t_inj = time.monotonic() - t_ini
        print(f"inyectada en {t_inj:.1f} s: "
              f"{json.dumps({k: v for k, v in reg.items() if k != 'antes'}, ensure_ascii=False, default=str)[:1500]}",
              flush=True)
        t1 = time.monotonic()
        while time.monotonic() - t1 < observar_s:
            time.sleep(cada_s)
            t = time.monotonic() - t1
            v = mod.verificar_activa(d)
            if duracion is None:
                esperada = True
            elif t + t_inj < duracion - margen:
                esperada = True
            elif t > duracion + margen:
                esperada = False
            else:
                esperada = None
            print(json.dumps({"t_s": int(t), "fase": "averia", "activa": v["ok"],
                              "esperada": esperada, **v["evidencia"]}, ensure_ascii=False,
                             default=str), flush=True)
            if esperada is not None and esperada != v["ok"]:
                ok = False
        if not ok:
            print("AVISO: alguna lectura no cumplió el contrato de persistencia", flush=True)
    except ram.Interrumpida as e:
        print(f"INTERRUMPIDA ({e}): se retira", flush=True)
        ok = False
    finally:
        for s in (signal.SIGTERM, signal.SIGINT):
            signal.signal(s, signal.SIG_IGN)
        t_r = time.monotonic()
        print(mod.revert(d), flush=True)
        r = mod.verificar_retirada(d)
        print(f"retirada en {time.monotonic() - t_r:.1f} s · verificada={r['ok']} · "
              f"{json.dumps(r['evidencia'], ensure_ascii=False, default=str)[:1500]}", flush=True)
        ok = ok and r["ok"]
    return ok
