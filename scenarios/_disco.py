#!/usr/bin/env python3
"""
Pieza COMÚN de las averías de DISCO 21–25 (diseño aprobado por el autor el 08-12-2026: «OK a
todas tus recomendaciones», decisiones D1–D7; CLAUDE.md §7.1).

  · Target con disco (D1): la 0.3.0 (workloads/http-workload-target-0.3.0) escribe cada `POST
    /data` en su registro de eventos, en su VOLUMEN PROPIO (D2/D3: fichero ext4 de 256 MiB montado
    en loop en cada nodo, `MONTAJE_NODO`, presentado como PV local + PVC `PVC` en cada cluster;
    manifests/target-data/), y tiene una caché de referencia en su almacenamiento temporal.
  · Condición previa de TODAS: la demanda de fondo de `_demanda.FONDO` (como en 15–20): sin
    peticiones el target no escribe en disco.
  · Registro: `efecto_disco()` (E/S del disco de fog, presión de E/S, volumen libre, escrituras
    del target y del batch, swap) y `journal_target()` (`/admin/journal` de cada pod: inaccesible
    a las herramientas).
  · `exec_target()`: el motor ejecuta código dentro del pod del target (`kubectl exec`), por
    ejemplo para llenar o vaciar su volumen (avería 21). Las herramientas evaluadas no pueden.
  · `probar()`: la misma prueba manual que las de RAM (`_ram.probar`).
"""

import json
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import _batch as batch
import _control as ctl
import _demanda as dem
import _ram as ram

CLUSTER = dem.CLUSTER
NODO = "fog"
NAMESPACE = dem.NAMESPACE
WORKLOAD = dem.WORKLOAD
CONTENEDOR = "http-workload-target"

PVC = "http-workload-target-data"
MONTAJE_NODO = "/var/lib/appdata/http-workload-target"     # manifests/target-data/crear-volumen.sh
DATA_DIR = "/data"
TAMANO_VOLUMEN_MI = 256

EXEC_INTENTOS = 3
EXEC_TIMEOUT_S = 60

# ============================================================
# Registro (solo lectura): disco de fog, volumen, target y batch
# ============================================================

_DEV = 'cluster="fog",device="sda"'          # el disco virtual de fog (sda3 → LVM dm-0 → /)
_SEL_TARGET = (f'job="p0-remote-kubelet-cadvisor",cluster="fog",namespace="{NAMESPACE}",'
               f'pod=~"{WORKLOAD}.*",container!="",container!="POD"')
_SEL_BATCH = (f'job="p0-remote-kubelet-cadvisor",cluster="fog",namespace="{batch.NAMESPACE}",'
              f'pod=~"{batch.JOB}.*",container!="",container!="POD"')
Q_DISCO = {
    # fracción del tiempo con E/S en curso (io_time): 100 % = disco saturado
    "disco_fog_ocupado_pct": f'100 * rate(node_disk_io_time_seconds_total{{{_DEV}}}[1m])',
    "disco_fog_escritura_mbs": f'rate(node_disk_written_bytes_total{{{_DEV}}}[1m]) / 1e6',
    "disco_fog_lectura_mbs": f'rate(node_disk_read_bytes_total{{{_DEV}}}[1m]) / 1e6',
    "disco_fog_espera_escritura_ms": (
        f'1000 * rate(node_disk_write_time_seconds_total{{{_DEV}}}[1m])'
        f' / rate(node_disk_writes_completed_total{{{_DEV}}}[1m])'),
    "presion_io_fog_pct": '100 * rate(node_pressure_io_waiting_seconds_total{cluster="fog"}[1m])',
    "volumen_libre_mi": (f'node_filesystem_avail_bytes{{cluster="fog",mountpoint="{MONTAJE_NODO}"}}'
                         ' / 1048576'),
    "raiz_fog_usada_pct": ('100 * (1 - node_filesystem_avail_bytes{cluster="fog",mountpoint="/"}'
                           ' / node_filesystem_size_bytes{cluster="fog",mountpoint="/"})'),
    "escritura_target_mbs": (f'max(sum by (device) (rate(container_fs_writes_bytes_total'
                             f'{{{_SEL_TARGET}}}[1m]))) / 1e6'),
    "escritura_batch_mbs": (f'max(sum by (device) (rate(container_fs_writes_bytes_total'
                            f'{{{_SEL_BATCH}}}[1m]))) / 1e6'),
    "swap_fog_usada_mi": dem.Q_SWAP_FOG_USADA_MI,
    "swapin_fog_pps": dem.Q_SWAPIN_FOG_PPS,
}
CLAVES_DISCO = tuple(Q_DISCO)


def metricas_disco() -> dict:
    """Las consultas de `Q_DISCO`, en paralelo. Solo registro; nunca lanza (None si no hay dato)."""
    with ThreadPoolExecutor(max_workers=len(Q_DISCO)) as ex:
        fut = {k: ex.submit(dem.prom, q) for k, q in Q_DISCO.items()}
        return {k: (None if f.result() is None else round(f.result(), 2)) for k, f in fut.items()}


def efecto_disco() -> dict:
    """`efecto_en_target()` (sonda, CPU, pods) + `metricas_disco()`. Solo registro: ninguna avería
    juzga con esto si está activa."""
    with ThreadPoolExecutor(max_workers=2) as ex:
        ft = ex.submit(dem.efecto_en_target)
        fd = ex.submit(metricas_disco)
        return {**ft.result(), **fd.result()}


def _resumen_journal(j: dict) -> dict:
    if "error" in j:
        return {"pod": j.get("pod"), "error": str(j["error"])[:200]}
    vol = j.get("volume") or {}
    dirs = j.get("dirs") or {}
    jo = j.get("journal") or {}
    return {"pod": j.get("pod"), "version": j.get("version"),
            "volumen_mi": None if vol.get("size_bytes") is None else round(vol["size_bytes"] / 2**20, 1),
            "volumen_libre_mi": None if vol.get("free_bytes") is None else round(vol["free_bytes"] / 2**20, 2),
            "volumen_usado_pct": vol.get("used_pct"),
            "dirs_mi": {k: round(v.get("bytes", 0) / 2**20, 2) for k, v in dirs.items()
                        if isinstance(v, dict)},
            "registro_roto": jo.get("broken"), "registro_error": jo.get("error"),
            "registro_pendientes": jo.get("pending"), "lote_ms_p95": jo.get("batch_ms_p95"),
            "registros_fallidos": jo.get("failed_records"),
            "cache": (j.get("cache") or {}).get("state"),
            "cache_mi": round((j.get("cache") or {}).get("bytes", 0) / 2**20, 1)}


def journal_target() -> list[dict]:
    """`/admin/journal` de cada pod del target (resumido). Solo registro; nunca lanza."""
    try:
        return [_resumen_journal(x) for x in ctl._a_todos(ctl.TARGET, "GET", "/admin/journal")]
    except Exception as e:  # noqa: BLE001 — registro
        return [{"error": repr(e)[:200]}]


# ============================================================
# Ejecutar dentro del target (motor; nunca las herramientas)
# ============================================================

def pods_exec() -> list[str]:
    """Pods del target en fog que no se están borrando y tienen IP (Running)."""
    return [p["pod"] for p in ctl.pods(CLUSTER, WORKLOAD) if p.get("ip")]


def exec_target(codigo: str, timeout: int = EXEC_TIMEOUT_S) -> dict:
    """Ejecuta `python3 -c codigo` en un pod vivo del target y devuelve la última línea de su
    salida como JSON. Prueba cada pod y reintenta (`EXEC_INTENTOS`). Lanza RuntimeError si no
    lo consigue en ninguno."""
    errores = []
    for intento in range(EXEC_INTENTOS):
        if intento:
            time.sleep(3)
        try:
            pods = pods_exec()
        except RuntimeError as e:
            errores.append(str(e)[:200])
            continue
        for pod in pods:
            r = dem.kubectl(dem.KUBECONFIG_FOG, "-n", NAMESPACE, "exec", pod, "-c", CONTENEDOR,
                            "--", "python3", "-c", codigo, timeout=timeout)
            if r.returncode == 0:
                lineas = [x for x in (r.stdout or "").splitlines() if x.strip()]
                try:
                    return {"pod": pod, **json.loads(lineas[-1])}
                except (IndexError, ValueError):
                    errores.append(f"{pod}: salida no JSON: {(r.stdout or '')[-200:]}")
                    continue
            errores.append(f"{pod}: {(r.stderr or '').strip()[:200]}")
    raise RuntimeError(f"no se pudo ejecutar en el target: {errores[-3:]}")


# ============================================================
# Comunes de la interfaz del motor
# ============================================================

def estado_dir_por_defecto(clave: str) -> Path:
    return ram.estado_dir_por_defecto(clave)


def preparar_fondo(clave: str, p: dict) -> dict:
    """CONDICIÓN PREVIA de 21–25, antes de la guardia: la demanda de fondo."""
    return {"t": dem.ahora_iso(), "antes": efecto_disco(), "fondo": ram.lanzar_fondo(clave, p)}


def probar(mod, params: dict | None, base_s: int, duracion_s: int, clave: str) -> bool:
    """La prueba manual de las averías de RAM: preparar → base → inject → vigilar → revert."""
    return ram.probar(mod, params, base_s, duracion_s, clave)
