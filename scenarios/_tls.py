#!/usr/bin/env python3
"""
Pasarela TLS (`tls-gateway`) delante del target: lo común de la avería 33.

Diseño aprobado por el autor el 10-12-2026 («Apruebo todo lo que recomiendas», decisiones T1–T7;
CLAUDE.md §7.1):
  · T1: la pasarela es un Deployment propio en fog (Karmada, como el target) que termina TLS en
    el 8443 y reenvía al Service del target por su nombre multicluster.
  · T2: solo el client de edge entra por TLS (client 0.2.3, `CA_FILE`); el client de cloud y la
    demanda de fondo siguen por HTTP directo al target.
  · T3: sonda TLS en cloudprober (`SONDA_TLS`), además de la de siempre.
  · T5: la «versión nueva» es la imagen 1.1.0 (1.3.0 desde el 10-12-2026) MÁS la rotación del
    certificado: la plantilla monta el Secret `SECRET_NUEVO`, emitido para los nombres internos
    del cluster y no para el nombre multicluster.
  · T6: CA propia; sus ficheros en `DIR_PKI` (fuera del repositorio). Los Secrets van
    directamente en fog, cloud y edge (como el PV y el PVC), no por Karmada.

Avería 42 (certificado caducado; decidido por el autor el 10-12-2026, recarga en caliente):
  · Canónica desde el 10-12-2026: pasarela 1.2.0 (la 1.0.0 + recarga del certificado cuando
    cambian los ficheros + tope de conexiones); la release nueva de la 33 pasa a ser la 1.3.0.
  · `crear_certificado_caducado()` firma con la CA (la clave de la CA solo la lee `openssl`, aquí
    nunca) un certificado igual que el canónico (misma clave, mismos nombres) pero caducado;
    `aplicar_secreto_canonico()` lo pone en el Secret canónico y la pasarela lo recarga sola.

Este módulo solo lee, salvo `parchear()`, `crear_secreto_nuevo()`, `borrar_secreto_nuevo()`,
`crear_certificado_caducado()` (solo en `DIR_PKI`), `aplicar_secreto_canonico()` y
`restaurar()`. Las claves privadas viajan por la entrada estándar de kubectl, nunca en la línea
de órdenes.
"""

import base64
import hashlib
import json
import os
import socket
import ssl
import subprocess
import tempfile
import time
from datetime import datetime, timedelta, timezone
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import _demanda as dem
import _despliegue as desp
import testbed

KUBE_KARMADA = desp.KUBE_KARMADA
KUBE_FOG = desp.KUBE_FOG
NAMESPACE = dem.NAMESPACE
DEPLOYMENT = "tls-gateway"
CONTENEDOR = "tls-gateway"
SERVICIO = "tls-gateway"
PUERTO_TLS = 8443
NOMBRE_SERVICIO = f"{SERVICIO}.{NAMESPACE}.svc.clusterset.local"

_REPO = f"{testbed.REGISTRO_IMAGENES}/tls-gateway"
IMAGEN_SANA = f"{_REPO}:1.2.0"           # canónica desde el 10-12-2026 (antes 1.0.0)
IMAGEN_NUEVA = f"{_REPO}:1.3.0"          # avería 33: la release que trae el certificado nuevo (antes 1.1.0)
VOLUMEN_CERT = "tls"
SECRET_CANONICO = "tls-gateway-cert"     # certificado con el nombre multicluster
SECRET_NUEVO = "tls-gateway-cert-v2"     # avería 33: solo los nombres internos del cluster
CLUSTERS_SECRET = ("fog", "cloud", "edge")

DIR_PKI = Path.home() / ".cache" / "p3" / "tls"
CERT_NUEVO = DIR_PKI / "tls-gateway-v2.crt"
CLAVE_NUEVO = DIR_PKI / "tls-gateway-v2.key"
CERT_CANONICO = DIR_PKI / "tls-gateway.crt"
CLAVE_CANONICO = DIR_PKI / "tls-gateway.key"
CERT_CADUCADO = DIR_PKI / "tls-gateway-caducado.crt"   # avería 42 (lo rehace cada inject)
SUJETO = f"/O=p0/CN={DEPLOYMENT}.{NAMESPACE}.svc"       # como manifests/target-tls/crear-pki.sh
NOMBRES_DNS = (DEPLOYMENT, f"{DEPLOYMENT}.{NAMESPACE}", f"{DEPLOYMENT}.{NAMESPACE}.svc",
               f"{DEPLOYMENT}.{NAMESPACE}.svc.cluster.local", NOMBRE_SERVICIO)

SONDA_TLS = "tls_gateway_fog_health"     # sonda HTTPS de cloudprober a través de la pasarela

_kubectl = desp._kubectl


def _kube(cluster: str) -> Path:
    return dem.KUBE_DIR / f"{cluster}.yaml"


# ============================================================
# Lecturas
# ============================================================

def _plantilla(dep: dict) -> dict:
    """Imagen del contenedor y Secret montado como certificado en una plantilla."""
    spec = dep.get("spec", {}).get("template", {}).get("spec", {})
    vols = {v.get("name"): v for v in spec.get("volumes") or []}
    secret = ((vols.get(VOLUMEN_CERT) or {}).get("secret") or {}).get("secretName")
    imagen = next((c.get("image") for c in spec.get("containers", [])
                   if c.get("name") == CONTENEDOR), None)
    return {"imagen": imagen, "secret": secret}


def leer_deployment(kubeconfig: Path) -> dict:
    r = _kubectl(kubeconfig, "-n", NAMESPACE, "get", "deployment", DEPLOYMENT, "-o", "json")
    if r.returncode != 0:
        return {"error": (r.stderr or "").strip()[:200]}
    dep = json.loads(r.stdout)
    st = dep.get("status", {})
    return {**_plantilla(dep),
            "generation": dep["metadata"].get("generation"),
            "observada": st.get("observedGeneration"),
            "revision": dep["metadata"].get("annotations", {}).get(
                "deployment.kubernetes.io/revision"),
            "replicas": dep.get("spec", {}).get("replicas"),
            "listas": st.get("readyReplicas", 0)}


def pods_pasarela() -> list[dict]:
    r = _kubectl(KUBE_FOG, "-n", NAMESPACE, "get", "pods", "-l", f"app={DEPLOYMENT}", "-o",
                 "json")
    if r.returncode != 0:
        raise RuntimeError(f"no se pudieron leer los pods de la pasarela: "
                           f"{(r.stderr or '').strip()[:200]}")
    out = []
    for p in json.loads(r.stdout).get("items", []):
        cs = p.get("status", {}).get("containerStatuses", []) or []
        out.append({"pod": p["metadata"]["name"], "fase": p.get("status", {}).get("phase"),
                    "listo": bool(cs) and all(c.get("ready") for c in cs),
                    "borrandose": bool(p["metadata"].get("deletionTimestamp")),
                    "reinicios": sum(int(c.get("restartCount", 0)) for c in cs),
                    **_plantilla({"spec": {"template": {"spec": p.get("spec", {})}}})})
    return out


def secretos(nombre: str = SECRET_NUEVO) -> dict:
    """¿Existe el Secret `nombre` en cada cluster? True / False / None (no se pudo leer)."""
    def uno(c):
        r = _kubectl(_kube(c), "-n", NAMESPACE, "get", "secret", nombre, "-o", "name",
                     "--ignore-not-found")
        return None if r.returncode != 0 else bool((r.stdout or "").strip())
    with ThreadPoolExecutor(max_workers=len(CLUSTERS_SECRET)) as ex:
        fut = {c: ex.submit(uno, c) for c in CLUSTERS_SECRET}
        return {c: f.result() for c, f in fut.items()}


def estado() -> dict:
    """Karmada (lo deseado), fog (lo propagado) y los pods (lo que corre). Nunca lanza."""
    def pods():
        try:
            return pods_pasarela()
        except RuntimeError as e:
            return [{"error": str(e)}]
    with ThreadPoolExecutor(max_workers=3) as ex:
        fk = ex.submit(leer_deployment, KUBE_KARMADA)
        ff = ex.submit(leer_deployment, KUBE_FOG)
        fp = ex.submit(pods)
        return {"karmada": fk.result(), "fog": ff.result(), "pods": fp.result()}


def vivo(p: dict) -> bool:
    return desp.vivo(p)


def coincide(e: dict, imagen: str, secret: str) -> dict:
    """`en_vigor`: Karmada, fog y TODOS los pods vivos (al menos uno) llevan esa imagen y ese
    Secret, estén o no listos. `listo`: además, todos los vivos listos."""
    quiere = {"imagen": imagen, "secret": secret}
    ok = lambda x: all(x.get(k) == v for k, v in quiere.items())  # noqa: E731
    pods = e.get("pods") or []
    error_pods = any("error" in p for p in pods)
    vivos = [p for p in pods if vivo(p)]
    c = {"karmada": "error" not in e.get("karmada", {"error": 1}) and ok(e["karmada"]),
         "fog": "error" not in e.get("fog", {"error": 1}) and ok(e["fog"]),
         "pods": (not error_pods) and bool(vivos) and all(ok(p) for p in vivos),
         "pods_viejos_borrandose": sum(1 for p in pods if p.get("borrandose")),
         "pods_vivos": len(vivos), "pods_listos": sum(1 for p in vivos if p.get("listo"))}
    c["en_vigor"] = c["karmada"] and c["fog"] and c["pods"]
    c["listo"] = c["en_vigor"] and c["pods_listos"] == c["pods_vivos"]
    return c


def en_canonico(e: dict) -> dict:
    c = coincide(e, IMAGEN_SANA, SECRET_CANONICO)
    return {**c, "ok": c["listo"] and c["pods_viejos_borrandose"] == 0}


# ============================================================
# Cambios (TOCAN EL TESTBED)
# ============================================================

def parchear(imagen: str, secret: str) -> dict:
    """Cambia la imagen y el Secret del certificado de la pasarela en Karmada (strategic merge:
    contenedores y volúmenes se mezclan por nombre)."""
    parche = {"spec": {"template": {"spec": {
        "containers": [{"name": CONTENEDOR, "image": imagen}],
        "volumes": [{"name": VOLUMEN_CERT, "secret": {"secretName": secret}}]}}}}
    r = _kubectl(KUBE_KARMADA, "-n", NAMESPACE, "patch", "deployment", DEPLOYMENT,
                 "--type=strategic", "-p", json.dumps(parche))
    if r.returncode != 0:
        raise RuntimeError(f"no se pudo parchear la pasarela en Karmada: "
                           f"{(r.stderr or '').strip()[:300]}")
    return {"t": dem.ahora_iso(), "parche": parche, "salida": (r.stdout or "").strip()}


def manifiesto_secreto(nombre: str, cert: Path, clave: Path) -> str:
    """Secret de tipo TLS en JSON (para `kubectl apply -f -`: la clave va por la entrada
    estándar)."""
    b64 = lambda p: base64.b64encode(Path(p).read_bytes()).decode()  # noqa: E731
    return json.dumps({
        "apiVersion": "v1", "kind": "Secret", "type": "kubernetes.io/tls",
        "metadata": {"name": nombre, "namespace": NAMESPACE, "labels": {"app": DEPLOYMENT}},
        "data": {"tls.crt": b64(cert), "tls.key": b64(clave)}})


def crear_secreto_nuevo() -> dict:
    """Crea `SECRET_NUEVO` en fog, cloud y edge (en paralelo). Lanza si falla en alguno."""
    if not (CERT_NUEVO.is_file() and CLAVE_NUEVO.is_file()):
        raise RuntimeError(f"faltan {CERT_NUEVO.name} o {CLAVE_NUEVO.name} en {DIR_PKI} "
                           f"(manifests/target-tls/crear-pki.sh)")
    texto = manifiesto_secreto(SECRET_NUEVO, CERT_NUEVO, CLAVE_NUEVO)

    def uno(c):
        r = _kubectl(_kube(c), "apply", "-f", "-", entrada=texto)
        return {"ok": r.returncode == 0, "salida": ((r.stdout or r.stderr) or "").strip()[:200]}
    with ThreadPoolExecutor(max_workers=len(CLUSTERS_SECRET)) as ex:
        fut = {c: ex.submit(uno, c) for c in CLUSTERS_SECRET}
        res = {c: f.result() for c, f in fut.items()}
    if not all(x["ok"] for x in res.values()):
        raise RuntimeError(f"no se pudo crear {SECRET_NUEVO}: {json.dumps(res)}")
    return {"t": dem.ahora_iso(), "clusters": res}


def borrar_secreto_nuevo() -> dict:
    """Borra `SECRET_NUEVO` en fog, cloud y edge. Idempotente; no lanza."""
    def uno(c):
        r = _kubectl(_kube(c), "-n", NAMESPACE, "delete", "secret", SECRET_NUEVO,
                     "--ignore-not-found", "--wait=false")
        return {"ok": r.returncode == 0, "salida": ((r.stdout or r.stderr) or "").strip()[:200]}
    with ThreadPoolExecutor(max_workers=len(CLUSTERS_SECRET)) as ex:
        fut = {c: ex.submit(uno, c) for c in CLUSTERS_SECRET}
        return {c: f.result() for c, f in fut.items()}


def esperar_en_vigor(comprobar, max_s: float = 240, cada_s: float = 3) -> dict:
    """Espera a que `comprobar(estado)` dé `en_vigor` sin pods viejos borrándose. No lanza."""
    t0 = time.monotonic()
    e, c = {}, {"en_vigor": False}
    while time.monotonic() - t0 < max_s:
        e = estado()
        c = comprobar(e)
        if c["en_vigor"] and c.get("pods_viejos_borrandose", 0) == 0:
            return {"ok": True, "tardo_s": round(time.monotonic() - t0, 1), "coincide": c,
                    "estado": e}
        time.sleep(cada_s)
    return {"ok": False, "tardo_s": round(time.monotonic() - t0, 1), "coincide": c, "estado": e}


def _canonica_lista(e: dict) -> dict:
    c = coincide(e, IMAGEN_SANA, SECRET_CANONICO)
    return {**c, "en_vigor": c["listo"]}


def restaurar(max_s: float = 240) -> dict:
    """Pasarela canónica (`IMAGEN_SANA` con `SECRET_CANONICO`, lista) y después `SECRET_NUEVO` borrado
    (primero la plantilla, para que ningún pod lo monte). Si ya estaba canónica no parchea.
    No lanza si el parche falla: lo dice en el resultado."""
    t0 = time.monotonic()
    res = {"cambio": False}
    if not en_canonico(estado())["ok"]:
        res["cambio"] = True
        try:
            res["parche"] = parchear(IMAGEN_SANA, SECRET_CANONICO)
        except RuntimeError as e:
            res["error_parche"] = str(e)
        r = esperar_en_vigor(_canonica_lista, max_s)
        res["coincide"] = r.get("coincide")
    res["secretos_borrados"] = borrar_secreto_nuevo()
    e = estado()
    c = en_canonico(e)
    res.update({"ok": c["ok"], "tardo_s": round(time.monotonic() - t0, 1), "canonico": c})
    return res


# ============================================================
# Avería 42: certificado caducado (recarga en caliente de la pasarela 1.2.0)
# ============================================================

def _der(pem: bytes | str) -> bytes:
    return ssl.PEM_cert_to_DER_cert(pem.decode() if isinstance(pem, bytes) else pem)


def info_certificado(der: bytes) -> dict:
    """Huella (SHA-256 del DER), validez y si está caducado ahora."""
    from cryptography import x509
    c = x509.load_der_x509_certificate(der)
    fin = c.not_valid_after_utc
    return {"huella": hashlib.sha256(der).hexdigest(), "not_before": c.not_valid_before_utc.isoformat(),
            "not_after": fin.isoformat(), "caducado": fin < datetime.now(timezone.utc)}


def huella_fichero(path: Path) -> str:
    return hashlib.sha256(_der(Path(path).read_bytes())).hexdigest()


def crear_certificado_caducado(hace_s: float = 600, dias: int = 365) -> dict:
    """Firma con la CA propia un certificado como el canónico (misma clave, mismo sujeto y
    nombres, mismas extensiones) válido durante `dias` y CADUCADO hace `hace_s`. Lo deja en
    `CERT_CADUCADO` (público; la clave es la del canónico). Lanza si openssl falla."""
    for f in (DIR_PKI / "ca.crt", DIR_PKI / "ca.key", CERT_CANONICO, CLAVE_CANONICO):
        if not f.is_file():
            raise RuntimeError(f"falta {f.name} en {DIR_PKI} (manifests/target-tls/crear-pki.sh)")
    fin = datetime.now(timezone.utc) - timedelta(seconds=hace_s)
    ini = fin - timedelta(days=dias)
    fmt = "%Y%m%d%H%M%SZ"
    with tempfile.TemporaryDirectory(dir=DIR_PKI) as t:
        os.chmod(t, 0o700)
        csr, ext = Path(t) / "c.csr", Path(t) / "c.ext"
        ext.write_text("subjectAltName=" + ",".join(f"DNS:{n}" for n in NOMBRES_DNS) + "\n"
                       "basicConstraints=critical,CA:FALSE\n"
                       "keyUsage=critical,digitalSignature,keyEncipherment\n"
                       "extendedKeyUsage=serverAuth\n"
                       "authorityKeyIdentifier=keyid\nsubjectKeyIdentifier=hash\n")
        pasos = [["openssl", "req", "-new", "-key", str(CLAVE_CANONICO), "-subj", SUJETO,
                  "-out", str(csr)],
                 ["openssl", "x509", "-req", "-in", str(csr), "-CA", str(DIR_PKI / "ca.crt"),
                  "-CAkey", str(DIR_PKI / "ca.key"), "-CAcreateserial", "-sha256",
                  "-not_before", ini.strftime(fmt), "-not_after", fin.strftime(fmt),
                  "-extfile", str(ext), "-out", str(Path(t) / "c.crt")]]
        for cmd in pasos:
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
            if r.returncode != 0:
                raise RuntimeError(f"openssl falló: {(r.stderr or '').strip()[:300]}")
        os.chmod(Path(t) / "c.crt", 0o600)
        os.replace(Path(t) / "c.crt", CERT_CADUCADO)
    return {"t": dem.ahora_iso(), **info_certificado(_der(CERT_CADUCADO.read_bytes()))}


def certificados_en_secreto(nombre: str = SECRET_CANONICO) -> dict:
    """Certificado que guarda el Secret `nombre` en cada cluster: huella, validez y si está
    caducado. None = no se pudo leer (o no existe)."""
    def uno(c):
        r = _kubectl(_kube(c), "-n", NAMESPACE, "get", "secret", nombre, "-o",
                     "jsonpath={.data.tls\\.crt}")
        if r.returncode != 0 or not (r.stdout or "").strip():
            return None
        try:
            return info_certificado(_der(base64.b64decode(r.stdout.strip())))
        except Exception:  # noqa: BLE001
            return None
    with ThreadPoolExecutor(max_workers=len(CLUSTERS_SECRET)) as ex:
        fut = {c: ex.submit(uno, c) for c in CLUSTERS_SECRET}
        return {c: f.result() for c, f in fut.items()}


def aplicar_secreto_canonico(cert: Path) -> dict:
    """Pone `cert` (con la clave canónica) en el Secret canónico de fog, cloud y edge. Lanza si
    falla en alguno."""
    texto = manifiesto_secreto(SECRET_CANONICO, cert, CLAVE_CANONICO)

    def uno(c):
        r = _kubectl(_kube(c), "apply", "-f", "-", entrada=texto)
        return {"ok": r.returncode == 0, "salida": ((r.stdout or r.stderr) or "").strip()[:200]}
    with ThreadPoolExecutor(max_workers=len(CLUSTERS_SECRET)) as ex:
        fut = {c: ex.submit(uno, c) for c in CLUSTERS_SECRET}
        res = {c: f.result() for c, f in fut.items()}
    if not all(x["ok"] for x in res.values()):
        raise RuntimeError(f"no se pudo actualizar {SECRET_CANONICO}: {json.dumps(res)}")
    return {"t": dem.ahora_iso(), "cert": Path(cert).name, "clusters": res}


_ip_dns = {"ip": None}


def certificado_servido(intentos: int = 3, timeout: float = 5.0) -> dict:
    """El certificado que sirve AHORA la pasarela por su nombre multicluster (resuelto en el DNS
    de Lighthouse, desde management), sin validarlo. Nunca lanza."""
    ultimo = None
    for i in range(intentos):
        if i:
            time.sleep(2)
        try:
            if _ip_dns["ip"] is None:
                _ip_dns["ip"] = dem.ip_lighthouse()
            ips = dem.resolver_a(NOMBRE_SERVICIO, _ip_dns["ip"])
            if not ips:
                ultimo = f"{NOMBRE_SERVICIO} no resuelve ({ips})"
                continue
            ctx = ssl.create_default_context()
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE
            with socket.create_connection((ips[0], PUERTO_TLS), timeout) as s:
                with ctx.wrap_socket(s, server_hostname=NOMBRE_SERVICIO) as t:
                    der = t.getpeercert(binary_form=True)
            return {"ok": True, "ip": ips[0], "intentos": i + 1, **info_certificado(der)}
        except Exception as e:  # noqa: BLE001
            ultimo = repr(e)[:200]
    return {"ok": False, "intentos": intentos, "error": ultimo}


def certificado_canonico() -> dict:
    """¿El Secret canónico guarda el certificado canónico en fog, cloud y edge, y la pasarela lo
    sirve? Solo lee; nunca lanza."""
    try:
        h = huella_fichero(CERT_CANONICO)
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": f"no se pudo leer {CERT_CANONICO.name}: {e!r}"[:200]}
    sec = certificados_en_secreto()
    srv = certificado_servido()
    en_secreto = all((v or {}).get("huella") == h for v in sec.values())
    servido = srv.get("huella") == h
    return {"ok": en_secreto and servido, "en_secreto": en_secreto, "servido": servido,
            "secretos": sec, "pasarela": srv}


def restaurar_certificado(max_s: float = 240) -> dict:
    """Vuelve a poner el certificado canónico en el Secret canónico (si algún cluster no lo tiene)
    y espera a que la pasarela lo sirva. No lanza: lo dice en el resultado."""
    t0 = time.monotonic()
    res = {"cambio": False}
    try:
        h = huella_fichero(CERT_CANONICO)
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": f"no se pudo leer {CERT_CANONICO.name}: {e!r}"[:200]}
    sec = certificados_en_secreto()
    if not all((v or {}).get("huella") == h for v in sec.values()):
        res["cambio"] = True
        try:
            res["secreto"] = aplicar_secreto_canonico(CERT_CANONICO)
        except RuntimeError as e:
            res["error_secreto"] = str(e)
    res["espera"] = esperar_servido(h, max_s)
    c = certificado_canonico()
    res.update({"ok": c["ok"], "tardo_s": round(time.monotonic() - t0, 1), "canonico": c})
    return res


def esperar_servido(huella: str, max_s: float = 240, cada_s: float = 5) -> dict:
    """Espera a que la pasarela sirva el certificado con esa huella. No lanza."""
    t0 = time.monotonic()
    s = {}
    while time.monotonic() - t0 < max_s:
        s = certificado_servido(intentos=1)
        if s.get("huella") == huella:
            return {"ok": True, "tardo_s": round(time.monotonic() - t0, 1), "servido": s}
        time.sleep(cada_s)
    return {"ok": False, "tardo_s": round(time.monotonic() - t0, 1), "servido": s}


# ============================================================
# Métricas (Prometheus)
# ============================================================

Q_TLS = {
    "sonda_tls_exito_pct": (f'100 * sum(rate(success{{job="cloudprober",probe="{SONDA_TLS}"}}[1m]))'
                            f' / sum(rate(total{{job="cloudprober",probe="{SONDA_TLS}"}}[1m]))'),
    "client_edge_errores_conexion_por_s": (
        'sum(rate(http_client_requests_total{job="http-workload-client",'
        'workload="http-workload-client",outcome="connection_error"}[1m]))'),
    "client_edge_ok_por_s": (
        'sum(rate(http_client_requests_total{job="http-workload-client",'
        'workload="http-workload-client",outcome="success"}[1m]))'),
}


def metricas() -> dict:
    """Sonda TLS y client de edge en el último minuto. None = sin dato."""
    with ThreadPoolExecutor(max_workers=len(Q_TLS)) as ex:
        fut = {k: ex.submit(dem.prom, q) for k, q in Q_TLS.items()}
        return {k: (round(v, 3) if v is not None else None) for k, v in
                ((k, f.result()) for k, f in fut.items())}
