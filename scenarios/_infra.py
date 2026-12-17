#!/usr/bin/env python3
"""
Pieza COMÚN de las averías 50–52 (grupos «Nodo e infraestructura» y «Observabilidad»), 10-12-2026.
Diseño aprobado por el autor el 10-12-2026 (CLAUDE.md §7.1, «Averías 50–52»): 50 = cluster caído
(partición de red de fog), 51 = reinicio del nodo de fog, 52 = monitorización de fog caída con la
aplicación sana.

QUÉ HAY
  · `Corte`: una cadena de iptables PROPIA en fog, con un proceso desacoplado (dead-man) que la
    quita sola a los `plazo_s` aunque el motor muera. La usan 50 (todo el tráfico de las tarjetas
    físicas salvo el SSH con management) y 52 (los puertos de recogida de las métricas).
  · Alcance de fog desde management sin `kubectl` (conexión TCP con un timeout corto): durante la
    50 y la 51 un `kubectl` a fog se queda colgado hasta su timeout.
  · «Fog de vuelta» (`vuelta()`, `esperar_vuelta()`) para la retirada de 50 y 51.
  · Lo que se ve desde fuera (`registro_efecto()`): las sondas, los clients y lo que ve Karmada.

EL CORTE (como el de P0, `evaluation/scenarios/s10_node_down.py`, con dos diferencias)
  · P0 cortaba solo el tráfico con management. Aquí no basta: los clients de edge y cloud llegan
    al target de fog DIRECTAMENTE por los túneles de Submariner (medido el 10-12-2026: tablas de
    rutas de Submariner por enp0s3, las 4 VMs comparten 192.168.0.0/24 y 192.168.1.0/24).
  · Se corta en las TARJETAS FÍSICAS (las de `/sys/class/net/*/device`: enp0s3 y enp0s8 en fog),
    no en lo, cni0, flannel.1 ni vx-submariner: la red interna del nodo sigue intacta (el kubelet
    sigue sondeando sus pods, nada se reinicia por el corte).
  · Entrada en la tabla `raw` (PREROUTING, antes del seguimiento de conexiones: también caen las
    conexiones ya abiertas) y salida en `mangle` (POSTROUTING: lo que sale del nodo y lo que
    reenvía). Nadie más añade reglas que corten la tabla antes (k3s, flannel y Submariner usan
    filter y nat; medido el 10-12-2026: raw vacía y mangle solo con las cadenas de aviso de
    kube-proxy). DROP, como P0: desde fuera, un nodo apagado o sin red no contesta.
  · Primero el dead-man (comprobado con `kill -0`), después las reglas, y los enganches a
    PREROUTING/POSTROUTING al final: una cadena a medias nunca llega a actuar. Si algo falla, se
    deshace todo y la avería no se inyecta.
  · La retirada COMPRUEBA (15-12-2026, tras la campaña del 12-12: fog quedó aislado 3 días porque el
    dead-man venció y el corte siguió puesto). El dead-man, al vencer, repite «quitar y comprobar»
    cada 5 s hasta que no queda nada; `quitar()` solo mata el dead-man cuando el corte ya no está, y
    si el nodo no contesta por SSH insiste hasta `PLAZO_QUITAR_S`; `estado()` no da por ausente un
    corte si `iptables` no se puede leer.
  · El script viaja por `_nodo.sudo()` (base64, contraseña por la entrada estándar), que lo pasa
    como ARGUMENTO de `sudo sh -c`: la marca del dead-man se compone por trozos dentro del script,
    así que entera solo aparece en la línea de órdenes del dead-man; las búsquedas usan
    `[x]resto` para no encontrarse a sí mismas.

FOG DE VUELTA (retirada de 50 y 51)
  · la API de fog (6443) acepta conexiones;
  · sus 3 scrapes (node-exporter, kube-state-metrics, cAdvisor) en up=1 y el nodo Ready;
  · el target y la pasarela TLS disponibles en fog;
  · con `completa`: además, los ServiceExports de los dos en fog y las dos sondas (la del target
    y la TLS) con la QoS del portón (≥ 0,99 en el último minuto, `motor/salud.py`).
  · en 51, además, otro `boot_id` (el nodo se reinició de verdad).
"""

import json
import re
import socket
import time
from pathlib import Path

import _control as ctl
import _demanda as dem
import _nodo as nodo
import testbed

NODO = dem.CLUSTER                                  # fog
NAMESPACE = dem.NAMESPACE
IP_MANAGEMENT = testbed.IP_MANAGEMENT
PUERTO_SSH = 22
PUERTO_API = 6443
DIR_NET = "/sys/class/net"
KUBE_KARMADA = dem.KUBE_DIR / "karmada.yaml"

JOBS_FOG = ("p0-remote-node-exporter", "p0-remote-kube-state-metrics",
            "p0-remote-kubelet-cadvisor")
SONDA_TLS = "tls_gateway_fog_health"
SONDAS = (dem.SONDA, SONDA_TLS)
DESPLIEGUES = ("http-workload-target", "tls-gateway")
UMBRAL_QOS = 0.99                                   # el del portón (motor/salud.py)

ALCANCE_TIMEOUT_S = 2.0
SUDO_LECTURA_INTENTOS = 3
SUDO_LECTURA_PAUSA_S = 2
PLAZO_DEADMAN_S = 1200                              # > T_MAX_SEGURIDAD_S (900) de 50 y 52
PLAZO_VUELTA_S = 600
PLAZO_QUITAR_S = 900                                # quitar un corte de un nodo que no contesta
QUITAR_PAUSA_SIN_SSH_S = 10
REINTENTO_DEADMAN_S = 5
CODIGOS_SIN_SSH = (124, 255)                        # timeout de `_nodo.sudo()` y fallo de ssh


def insistir_quitar(n: str, script: str, intentos: int = 3,
                    plazo_s: float = PLAZO_QUITAR_S) -> dict:
    """Ejecuta `script` (idempotente, dice «quitado» solo si ha comprobado que no queda nada) hasta
    que lo diga: `intentos` veces si el nodo contesta, y hasta `plazo_s` mientras el nodo no
    conteste por SSH (12-12-2026: fog congelado; la lectura siguiente, 65 s después, ya entró)."""
    t0, i = time.monotonic(), 0
    while True:
        i += 1
        r = nodo.sudo(n, script, timeout=40)
        if r.returncode == 0 and "quitado" in (r.stdout or ""):
            return {"ok": True, "intentos": i}
        sin_ssh = r.returncode in CODIGOS_SIN_SSH
        if i >= intentos and not (sin_ssh and time.monotonic() - t0 < plazo_s):
            return {"ok": False, "intentos": i, "codigo": r.returncode,
                    "error": ((r.stderr or "").strip() or (r.stdout or "").strip())[:200]}
        time.sleep(QUITAR_PAUSA_SIN_SSH_S if sin_ssh else SUDO_LECTURA_PAUSA_S)


def hasta_limpio(quitar: str, limpio: str) -> str:
    """Una línea SIN comillas simples para el dead-man: quita y comprueba, hasta que no queda nada."""
    return (f"while :; do {quitar}; if {limpio}; then break; fi; "
            f"sleep {REINTENTO_DEADMAN_S}; done")


def quitar_y_comprobar(quitar: str, limpio: str, matar: str) -> str:
    """El script de `quitar()`: el dead-man solo se mata si ya no queda nada que quitar."""
    return (f"{quitar}\nif {limpio}; then\n{matar}\necho quitado\n"
            'else\necho "sigue puesto"\nexit 7\nfi\n')


def ahora_iso() -> str:
    return dem.ahora_iso()


def ip_nodo(n: str = NODO) -> str:
    return nodo.host(n).split("@")[-1]


# ============================================================
# Lecturas desde management (sin kubectl a fog)
# ============================================================

def alcanzable(puerto: int = PUERTO_API, timeout: float = ALCANCE_TIMEOUT_S,
               ip: str | None = None) -> bool:
    """¿Acepta fog una conexión TCP en `puerto`? Nunca lanza."""
    try:
        with socket.create_connection((ip or ip_nodo(), puerto), timeout=timeout):
            return True
    except OSError:
        return False


def consulta_qos(sonda: str) -> str:
    """La misma QoS que el portón del motor (`motor/salud.py`, `consulta_qos`)."""
    return f'sum(rate(success{{probe="{sonda}"}}[1m])) / sum(rate(total{{probe="{sonda}"}}[1m]))'


def q_up(jobs=JOBS_FOG, cluster: str = NODO) -> str:
    return f'min(up{{cluster="{cluster}",job=~"{"|".join(jobs)}"}})'


Q_NODO_READY = (f'min(kube_node_status_condition{{cluster="{NODO}",condition="Ready",'
                'status="true"})')


def q_disponibles(dep: str) -> str:
    return (f'max(kube_deployment_status_replicas_available{{cluster="{NODO}",'
            f'namespace="{NAMESPACE}",deployment="{dep}"}})')


def up_por_job(cluster: str = NODO) -> dict:
    """up de cada scrape del cluster (incluido Kepler), según Prometheus."""
    try:
        import requests
        r = requests.get(f"{dem.PROMETHEUS_URL}/api/v1/query",
                         params={"query": f'up{{cluster="{cluster}"}}'}, timeout=5)
        r.raise_for_status()
        return {x["metric"].get("job"): float(x["value"][1]) for x in r.json()["data"]["result"]}
    except Exception as e:
        return {"error": repr(e)[:200]}


def qos() -> dict:
    return {s: dem.prom(consulta_qos(s)) for s in SONDAS}


def karmada_fog() -> dict:
    """Lo que Karmada ve del cluster fog: la condición Ready y los taints."""
    r = dem.kubectl(KUBE_KARMADA, "get", "clusters.cluster.karmada.io", NODO, "-o", "json",
                    timeout=10)
    if r.returncode != 0:
        return {"error": (r.stderr or "").strip()[:200]}
    try:
        d = json.loads(r.stdout)
    except ValueError as e:
        return {"error": repr(e)[:200]}
    ready = next((c for c in d.get("status", {}).get("conditions", []) or []
                  if c.get("type") == "Ready"), {})
    return {"ready": ready.get("status"), "motivo": ready.get("reason"),
            "desde": ready.get("lastTransitionTime"),
            "taints": [{k: t.get(k) for k in ("key", "effect", "timeAdded")}
                       for t in d.get("spec", {}).get("taints") or []]}


def service_exports() -> dict:
    """ServiceExports del target y de la pasarela en fog (kubectl a fog)."""
    r = dem.kubectl(dem.KUBECONFIG_FOG, "-n", NAMESPACE, "get", "serviceexports", "-o", "name",
                    timeout=15)
    if r.returncode != 0:
        return {"ok": False, "error": (r.stderr or "").strip()[:200]}
    nombres = sorted(x.split("/", 1)[-1] for x in r.stdout.split())
    return {"ok": all(d in nombres for d in DESPLIEGUES), "presentes": nombres}


def registro_efecto() -> dict:
    """Lo que se ve desde fuera, sin `kubectl` a fog: sondas, clients, API de fog y Karmada."""
    return {"qos": qos(), "api_fog": alcanzable(), "karmada": karmada_fog(),
            "clients": ctl.metricas_clients()}


# ============================================================
# Órdenes como root en fog
# ============================================================

def sudo_leer(script: str, timeout: int = 30) -> tuple:
    """`_nodo.sudo()` para scripts SIN efectos, con reintentos (como `_nodo.leer()`)."""
    r = None
    for i in range(1, SUDO_LECTURA_INTENTOS + 1):
        if i > 1:
            time.sleep(SUDO_LECTURA_PAUSA_S)
        r = nodo.sudo(NODO, script, timeout=timeout)
        if r.returncode == 0:
            return r, i
    return r, SUDO_LECTURA_INTENTOS


def boot_id() -> str | None:
    """Identificador del arranque actual de fog (cambia en cada reinicio). None si no contesta."""
    r, _ = nodo.leer(NODO, "cat /proc/sys/kernel/random/boot_id", timeout=10, intentos=1)
    b = (r.stdout or "").strip()
    return b if r.returncode == 0 and re.fullmatch(r"[0-9a-f-]{36}", b) else None


# ============================================================
# El corte: cadena de iptables propia en fog con dead-man
# ============================================================

_NOMBRE_OK = re.compile(r"[A-Z0-9][A-Z0-9-]{0,19}")
_MARCA_OK = re.compile(r"[a-z0-9][a-z0-9-]{3,40}")
_REGLA_OK = re.compile(r"[A-Za-z0-9 ./:_$-]+")


class Corte:
    """Cadena `<nombre>-E` en raw/PREROUTING (entrada) y, si hay reglas de salida, `<nombre>-S`
    en mangle/POSTROUTING. Las reglas son plantillas con `IF` = cada tarjeta física del nodo."""

    def __init__(self, nombre: str, entrada: list[str], salida: list[str] | None, marca: str,
                 dir_net: str = DIR_NET):
        if not _NOMBRE_OK.fullmatch(nombre):
            raise ValueError(f"nombre de cadena no válido: {nombre!r}")
        if not _MARCA_OK.fullmatch(marca):
            raise ValueError(f"marca no válida: {marca!r}")
        for r in list(entrada) + list(salida or []):
            if "IF" not in r.split() or not _REGLA_OK.fullmatch(r) or "'" in r:
                raise ValueError(f"regla no válida (sin «IF» o con caracteres raros): {r!r}")
        if not entrada:
            raise ValueError("sin reglas de entrada")
        self.nombre = nombre
        self.entrada = list(entrada)
        self.salida = list(salida or [])
        self.marca = marca
        self.dir_net = dir_net

    # --- piezas de los scripts
    def enganches(self) -> list[tuple[str, str, str]]:
        """(tabla, cadena padre, cadena propia)."""
        e = [("raw", "PREROUTING", f"{self.nombre}-E")]
        if self.salida:
            e.append(("mangle", "POSTROUTING", f"{self.nombre}-S"))
        return e

    def patron(self) -> str:
        """Patrón de `pgrep -f` que encuentra el dead-man y no a quien lo busca."""
        return f"[{self.marca[0]}]{self.marca[1:]}"

    def quitar_1l(self) -> str:
        """Quita las cadenas (idempotente). Una línea SIN comillas simples: va dentro del
        dead-man."""
        partes = []
        for tabla, padre, cadena in self.enganches():
            partes += [f"while iptables -w 10 -t {tabla} -D {padre} -j {cadena} 2>/dev/null; "
                       "do :; done",
                       f"iptables -w 10 -t {tabla} -F {cadena} 2>/dev/null",
                       f"iptables -w 10 -t {tabla} -X {cadena} 2>/dev/null"]
        return "; ".join(partes) + "; true"

    def limpio_1l(self) -> str:
        """Condición de shell: las tablas se pueden leer y no queda ni cadena ni enganche. Una
        línea SIN comillas simples."""
        return " && ".join(f'L=$(iptables -w 10 -t {tabla} -S 2>/dev/null) && '
                           f'case "$L" in *{cadena}*) false;; *) true;; esac'
                           for tabla, _, cadena in self.enganches())

    def matar_deadman(self) -> str:
        """Mata el GRUPO de cada dead-man (su `sh` y su `sleep`). `sh` en los nodos es dash: su
        `kill` no admite `--` («Illegal number: -», medido el 11-12-2026), así que la forma
        anterior, `kill -TERM -- -P`, fallaba y el respaldo solo mataba el `sh`, dejando el
        `sleep` huérfano hasta su plazo (sin efecto: ya no hacía nada al despertar).
        `kill -TERM -P` funciona en dash y en bash."""
        return (f"for p in $(pgrep -f '{self.patron()}' 2>/dev/null); do "
                "kill -TERM -$p 2>/dev/null || kill -TERM $p 2>/dev/null; done; true")

    def script_cortar(self, plazo_s: float) -> str:
        plazo = int(round(float(plazo_s)))
        if not 30 <= plazo <= 3600:
            raise ValueError(f"plazo del dead-man {plazo_s} fuera de [30, 3600] s")
        lineas = [
            self.quitar_1l(),
            self.matar_deadman(),
            'IFS_F=""',
            f'for d in {self.dir_net}/*; do [ -e "$d/device" ] && IFS_F="$IFS_F ${{d##*/}}"; done',
            '[ -n "$IFS_F" ] || { echo "sin tarjetas fisicas"; exit 3; }',
            # La marca, por trozos: `_nodo.sudo()` pasa este script como ARGUMENTO, así que con la
            # marca entera el `pgrep` del dead-man encontraría también a este script (y a sudo).
            f"M='{self.marca[:3]}'\"{self.marca[3:]}\"",
            f"setsid sh -c 'sleep {plazo}; {hasta_limpio(self.quitar_1l(), self.limpio_1l())}' \"$M\" "
            ">/dev/null 2>&1 </dev/null &",
            "DM=$!",
            "sleep 0.3",
            'kill -0 $DM 2>/dev/null || { echo "deadman no armado"; exit 4; }',
            'echo "deadman $DM"',
            'echo "tarjetas$IFS_F"',
        ]
        for (tabla, _, cadena), reglas in zip(self.enganches(), (self.entrada, self.salida)):
            lineas.append(f"iptables -w 10 -t {tabla} -N {cadena} || exit 5")
            lineas.append("for i in $IFS_F; do")
            for r in reglas:
                lineas.append(f"  iptables -w 10 -t {tabla} -A {cadena} "
                              f"{' '.join('$i' if x == 'IF' else x for x in r.split())} || exit 5")
            lineas.append("done")
        for tabla, padre, cadena in self.enganches():
            lineas.append(f"iptables -w 10 -t {tabla} -I {padre} 1 -j {cadena} || exit 5")
        lineas.append('echo "cortado"')
        return "\n".join(lineas) + "\n"

    def script_quitar(self) -> str:
        return quitar_y_comprobar(self.quitar_1l(), self.limpio_1l(), self.matar_deadman())

    def script_estado(self) -> str:
        """Por cada cadena: «C <cadena> <existe 0/1> <reglas> <enganches>»; «DM <pids>». Sale con 6
        si una tabla no se puede leer: sin eso, una cadena ilegible parecería ausente."""
        lineas = [f"iptables -w 10 -t {tabla} -S >/dev/null || exit 6"
                  for tabla, _, _ in self.enganches()]
        for tabla, padre, cadena in self.enganches():
            lineas.append(
                f"if iptables -w 10 -t {tabla} -S {cadena} >/dev/null 2>&1; then e=1; "
                f"n=$(iptables -w 10 -t {tabla} -S {cadena} | grep -c '^-A '); else e=0; n=0; fi; "
                f"g=$(iptables -w 10 -t {tabla} -S {padre} | grep -c -- '-j {cadena}$'); "
                f'echo "C {cadena} $e $n $g"')
        lineas.append(f'echo "DM $(pgrep -f \'{self.patron()}\' | tr \'\\n\' \' \')"')
        return "\n".join(lineas) + "\n"

    # --- órdenes en fog
    def cortar(self, plazo_s: float = PLAZO_DEADMAN_S) -> dict:
        """Arma el dead-man y aplica las cadenas. Si algo falla, lo deshace y lanza."""
        r = nodo.sudo(NODO, self.script_cortar(plazo_s), timeout=40)
        salida = (r.stdout or "").strip()
        res = {"codigo": r.returncode, "salida": salida[-300:],
               "error": (r.stderr or "").strip()[:200], "t": ahora_iso()}
        m = re.search(r"deadman (\d+)", salida)
        res["deadman"] = int(m.group(1)) if m else None
        m = re.search(r"tarjetas (.+)", salida)
        res["tarjetas"] = m.group(1).split() if m else []
        if r.returncode != 0 or "cortado" not in salida:
            res["deshacer"] = self.quitar()
            raise RuntimeError(f"no se pudo aplicar el corte {self.nombre}: {json.dumps(res)}")
        return res

    def quitar(self, intentos: int = 3) -> dict:
        """Quita las cadenas, comprueba que no quedan y mata el dead-man. Idempotente; reintenta
        (no tiene efectos acumulables; ver `insistir_quitar()`)."""
        return insistir_quitar(NODO, self.script_quitar(), intentos)

    def estado(self) -> dict:
        """{ok (se pudo leer), activo, ausente, cadenas, deadman, intentos}. Solo lectura."""
        r, n = sudo_leer(self.script_estado())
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


# ============================================================
# Fog de vuelta (retirada de 50 y 51)
# ============================================================

def vuelta(boot_id_antes: str | None = None, completa: bool = True) -> dict:
    """¿Ha vuelto fog? (ver el docstring). Nunca lanza."""
    ev = {"t": ahora_iso(), "api": alcanzable()}
    ev["scrapes"] = dem.prom(q_up())
    ev["nodo_ready"] = dem.prom(Q_NODO_READY)
    ev["disponibles"] = {d: dem.prom(q_disponibles(d)) for d in DESPLIEGUES}
    ok = (ev["api"] and ev["scrapes"] == 1 and ev["nodo_ready"] == 1
          and all((v or 0) >= 1 for v in ev["disponibles"].values()))
    if boot_id_antes:
        b = boot_id()
        ev["boot_id"] = b
        ev["reiniciado"] = b is not None and b != boot_id_antes
        ok = ok and ev["reiniciado"]
    if completa:
        ev["service_exports"] = service_exports() if ev["api"] else {"ok": False,
                                                                     "error": "API de fog caída"}
        ev["qos"] = qos()
        ok = (ok and ev["service_exports"]["ok"]
              and all(v is not None and v >= UMBRAL_QOS for v in ev["qos"].values()))
    ev["ok"] = bool(ok)
    return ev


def esperar_vuelta(plazo_s: float = PLAZO_VUELTA_S, boot_id_antes: str | None = None,
                   completa: bool = True, cada_s: float = 10, dormir=time.sleep) -> dict:
    """Espera a que fog vuelva. `t_s` = lo que tardó (o el plazo, si no volvió)."""
    t0 = time.monotonic()
    while True:
        v = vuelta(boot_id_antes, completa)
        t = round(time.monotonic() - t0, 1)
        if v["ok"] or t >= plazo_s:
            return {"ok": v["ok"], "t_s": t, "ultima": v}
        dormir(cada_s)
