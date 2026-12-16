"""Borrado de los eventos de Kubernetes antes de cada guardia (15-12-2026, opción C del autor).

POR QUÉ: los eventos viven 1 h y cada run dura ~12 min, así que `kubectl get events` enseñaba a la
herramienta lo que hizo el run ANTERIOR (medido en s48 run_002 y s55 run_002), aunque el prompt le
prohíba mirar antes de su guardia. Se borran justo antes de fijar el inicio de la guardia, después
de la higiene y de la condición previa.

QUÉ BORRA: solo los objetos Event del namespace de la aplicación (`p0-app`), en los cuatro clusters
y en Karmada. No toca ningún otro objeto. Es un historial: no afecta a las aplicaciones.

QUÉ NO CUBRE: el historial de versiones del Deployment (ReplicaSets y su revisión), los reinicios
acumulados de los pods, las series de Prometheus ni los eventos de otros namespaces.

Si un cluster falla se anota y el run sigue: reduce una fuga, no es una condición de seguridad.
"""
from __future__ import annotations

import json
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

DIR_KUBE = Path.home() / ".kube" / "p0"
CLUSTERS = ("management", "edge", "fog", "cloud", "karmada")
NAMESPACES = ("p0-app",)
TIMEOUT_S = 20


def _kubectl(cluster: str, *args: str):
    return subprocess.run(["kubectl", "--kubeconfig", str(DIR_KUBE / f"{cluster}.yaml"),
                           f"--request-timeout={TIMEOUT_S - 5}s", *args],
                          capture_output=True, text=True, timeout=TIMEOUT_S)


def _borrar_uno(cluster: str, namespace: str, kubectl) -> dict:
    """Un solo DELETE a la colección: el servidor los borra todos y devuelve la lista."""
    try:
        r = kubectl(cluster, "delete", "--raw", f"/api/v1/namespaces/{namespace}/events")
    except (subprocess.TimeoutExpired, OSError) as e:
        return {"ok": False, "error": repr(e)[:200]}
    if r.returncode != 0:
        return {"ok": False, "error": (r.stderr or "").strip()[:200]}
    try:
        n = len(json.loads(r.stdout).get("items") or [])
    except (ValueError, AttributeError):
        n = None                                # borrados, pero sin poder contarlos
    return {"ok": True, "borrados": n}


def borrar_eventos(log, kubectl=None) -> dict:
    """Borra los eventos de NAMESPACES en CLUSTERS, a la vez. Nunca lanza excepción por un fallo
    de kubectl: queda en el resultado, en run.json y en el diario."""
    kubectl = kubectl or _kubectl
    pares = [(c, ns) for c in CLUSTERS for ns in NAMESPACES]
    with ThreadPoolExecutor(len(pares)) as ex:
        rs = dict(zip(pares, ex.map(lambda p: _borrar_uno(*p, kubectl), pares)))
    fallos = {f"{c}/{ns}": r["error"] for (c, ns), r in rs.items() if not r["ok"]}
    total = sum(r.get("borrados") or 0 for r in rs.values())
    log(f"   eventos de Kubernetes borrados antes de la guardia: {total} en {', '.join(NAMESPACES)}"
        + (f" · AVISO, no se pudo en {fallos}" if fallos else ""))
    return {"ok": not fallos, "total": total,
            "detalle": {f"{c}/{ns}": r for (c, ns), r in rs.items()}}
