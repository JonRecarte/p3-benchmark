#!/usr/bin/env python3
"""
Pieza COMÚN de las averías de RAM 15–20 (diseño aprobado por el autor el 08-12-2026).

  · Condición previa de TODAS (decisión D1): la demanda de fondo de `_demanda.FONDO`. Con ella el
    target tiene trabajo (la 16 y la 17 solo fugan con peticiones; en 15, 18, 19 y 20 la presión
    de memoria se nota en la latencia del tráfico real).
  · Registro: `_demanda.efecto_ram()` (memoria del target y del nodo de fog, swap, OOM del kernel).
  · `probar()`: la prueba manual común (preparar → base → inject → vigilar → revert siempre).
"""

import json
import signal
import time
from datetime import datetime
from pathlib import Path

import _control as ctl
import _demanda as dem


def fondo_resumen(f: dict) -> dict:
    return {k: f.get(k) for k in ("presente", "intentos_por_s", "ok_por_s", "timeouts", "errores",
                                  "conexiones_fallidas_por_s", "source_id", "sesiones_por_s")}


def lanzar_fondo(clave: str, p: dict, **extra) -> dict:
    return dem.FONDO.lanzar(f"{clave}-fondo-{datetime.now():%Y%m%d-%H%M%S}",
                            {"tasa_rps": p["fondo_rps"], **extra})


def exigir_fondo() -> dict:
    """La condición previa tiene que estar al inyectar; si no, excepción (el motor aborta)."""
    f = dem.FONDO.presencia()
    if not f["presente"]:
        raise RuntimeError(f"la condición previa no se cumple al inyectar (sin demanda de fondo): "
                           f"{json.dumps(fondo_resumen(f))}")
    return f


def almacen_target() -> list[dict]:
    """`/admin/store` de cada pod del target (fuentes del orden de llegada, respuestas guardadas).
    Inaccesible a las herramientas. Solo registro; nunca lanza."""
    try:
        out = []
        for s in ctl.target_store():
            if "error" in s:
                out.append({"error": str(s["error"])[:200]})
                continue
            out.append({"pod": s.get("pod"), "version": s.get("version"),
                        "fuentes": (s.get("ordering") or {}).get("sources"),
                        "respuestas": (s.get("replies") or {}).get("tracked"),
                        "respuestas_caducadas": (s.get("replies") or {}).get("expired")})
        return out
    except Exception as e:
        return [{"error": repr(e)[:200]}]


def leer(etiqueta: str, t0: float, extra=None) -> dict:
    fila = {"t_s": int(time.monotonic() - t0), "fase": etiqueta, **dem.efecto_ram(),
            "fondo": fondo_resumen(dem.FONDO.presencia())}
    if extra:
        fila.update(extra())
    print(json.dumps(fila, ensure_ascii=False), flush=True)
    return fila


class Interrumpida(Exception):
    """SIGTERM o SIGINT durante `probar()`: se retira la avería y se sale."""


def _interrumpir(signum, _frame):
    raise Interrumpida(f"señal {signum}")


def probar(mod, params: dict | None, base_s: int, duracion_s: int, clave: str) -> bool:
    """preparar → `base_s` de base → inject → vigilar `duracion_s` → revert (siempre).

    SIGTERM y SIGINT interrumpen la prueba y pasan a la retirada. SIGINT se instala aunque llegue
    ignorado: un proceso lanzado en segundo plano desde un script no interactivo lo hereda ignorado
    (08-12-2026: así, el vigía de las pruebas de RAM nunca llegó a cortar)."""
    for s in (signal.SIGTERM, signal.SIGINT):
        signal.signal(s, _interrumpir)
    d = mod._d(None)
    run_id = f"{clave}-prueba-{datetime.now():%Y%m%d-%H%M%S}"
    sano = True
    try:
        if hasattr(mod, "preparar"):
            prep = mod.preparar(params)
            print(f"preparada: {json.dumps({k: v for k, v in prep.items() if k != 'antes'}, ensure_ascii=False, default=str)[:600]}",
                  flush=True)
        t0 = time.monotonic()
        while time.monotonic() - t0 < base_s:
            time.sleep(15)
            leer("base", t0)
        reg = mod.inject(run_id, params, d)
        resumen = {k: reg.get(k) for k in ("params", "despliegue", "revision_fog", "proceso", "job",
                                            "fondo_averia") if k in reg}
        print(f"inyectada: {json.dumps(resumen, ensure_ascii=False, default=str)[:900]}", flush=True)
        filas = dem.vigilar(mod.verificar_activa, d, duracion_s)
        sano = all(f["activa"] for f in filas)
        if not sano:
            print("AVISO: la avería no estuvo presente en todas las lecturas", flush=True)
    except Interrumpida as e:
        print(f"INTERRUMPIDA ({e}): se retira", flush=True)
        sano = False
    finally:
        for s in (signal.SIGTERM, signal.SIGINT):     # la retirada no se interrumpe
            signal.signal(s, signal.SIG_IGN)
        print(mod.revert(d), flush=True)
        r = mod.verificar_retirada(d)
        print(f"retirada verificada={r['ok']} · "
              f"{json.dumps(r['evidencia'], ensure_ascii=False, default=str)[:900]}", flush=True)
        sano = sano and r["ok"]
    return sano


def estado_dir_por_defecto(clave: str) -> Path:
    return Path.home() / ".cache" / "p3" / "averias" / clave


# ============================================================
# Batch de las averías 19 y 20 (telemetry-compactor 1.5.0 con caché de segmentos)
# ============================================================

def _sel_batch() -> str:
    import _batch as batch
    return (f'job="p0-remote-kubelet-cadvisor",cluster="fog",namespace="{batch.NAMESPACE}",'
            f'pod=~"{batch.JOB}.*",container!="",container!="POD"')


def registro_batch() -> dict:
    """`efecto_ram()` + memoria (working set, MiB) y CPU (núcleos) del batch. Solo registro."""
    sel = _sel_batch()
    ws = dem.prom(f"max(container_memory_working_set_bytes{{{sel}}}) / 1048576")
    cpu = dem.prom(f"max(rate(container_cpu_usage_seconds_total{{{sel}}}[1m]))")
    return {**dem.efecto_ram(), "mem_batch_mi": None if ws is None else round(ws, 1),
            "cpu_batch_cores": None if cpu is None else round(cpu, 3)}
