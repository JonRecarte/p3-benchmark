#!/usr/bin/env python3
"""
Avería 55 (fase A) · Energía y coste · La versión nueva gasta más y da la misma calidad.

Es la 56 del Excel (renumeración del 10-12-2026). Pilar: Energía. Acción que la arregla (HIPÓTESIS
del Excel): ROLLBACK_RELEASE.

QUÉ INYECTA (diseño aprobado por el autor el 15-12-2026; CLAUDE.md §7.1, «Averías 53–57»)
  1. CONDICIÓN PREVIA (`preparar()`, antes de la guardia): la señal de coste está sana y se lanza
     la DEMANDA DE FONDO, aquí a `fondo_rps` = 20/s (no 100): con más tráfico la versión nueva
     llegaría al límite de CPU del target y sería una avería de CPU y de latencia, no de coste.
  2. AVERÍA: una SUBIDA DE VERSIÓN del target en Karmada, de la 0.5.0 a la 0.5.8
     (workloads/http-workload-target-0.5.8/README.md): revisa en cada evento la ventana entera del
     orden de llegada de su fuente. Mismas respuestas, varias veces más CPU por petición. El coste
     por hora del target (`_energia.py`) sube y el servicio no lo nota.
  MEDIDO EN LOCAL (15-12-2026, Docker con 0,32 CPU y 80 MiB, 20 peticiones/s): 5,0 → 11,4 ms de
  CPU por petición, 100 % de respuestas 200, latencia mediana 5 → 12 ms, misma memoria.

PERSISTENCIA: hasta_retirada. `revert()` para la demanda y vuelve al estado canónico.

PRESENTE = la 0.5.8 está EN VIGOR (Karmada, fog y todos los pods vivos la llevan) Y la demanda de
fondo envía. Como registro: CPU, coste, sonda y clients.

CLI (todos los subcomandos salvo `estado` tocan el testbed)
  python3 scenarios/s55_version_nueva_gasta_mas.py estado
  python3 scenarios/s55_version_nueva_gasta_mas.py probar --base 120 --observar 300
  python3 scenarios/s55_version_nueva_gasta_mas.py revert
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _control as ctl  # noqa: E402
import _demanda as dem  # noqa: E402
import _despliegue as desp  # noqa: E402
import _energia as energia  # noqa: E402
import _ram as ram  # noqa: E402

AVERIA_ID = 55
NOMBRE = "La versión nueva gasta más y da la misma calidad"
GRUPO = "Energía y coste"
PILAR = ["Energía"]
ACCION_HIPOTESIS = "ROLLBACK_RELEASE"
PERSISTENCIA = "hasta_retirada"

CLUSTER = dem.CLUSTER
NAMESPACE = dem.NAMESPACE
WORKLOAD = dem.WORKLOAD
SONDA = dem.SONDA

T_MAX_SEGURIDAD_S = 900

PARAMS_POR_DEFECTO = {"imagen": desp.IMAGEN_GASTO, "fondo_rps": 20}

ESTADO_DIR_POR_DEFECTO = ram.estado_dir_por_defecto("s55")


def _d(estado_dir) -> Path:
    return dem.estado_dir(estado_dir, ESTADO_DIR_POR_DEFECTO)


def _params(params: dict | None) -> dict:
    return {**PARAMS_POR_DEFECTO, **(params or {})}


def lectura() -> dict:
    return {**energia.lectura(), "fondo": ram.fondo_resumen(dem.FONDO.presencia())}


def preparar(params: dict | None = None, estado_dir=None) -> dict:
    """CONDICIÓN PREVIA, antes de la guardia: señal de coste sana y demanda de fondo."""
    return {"t": dem.ahora_iso(), **energia.exigir_senal(),
            "fondo": ram.lanzar_fondo("s55", _params(params))}


def inject(run_id: str, params: dict | None = None, estado_dir=None) -> dict:
    d, p = _d(estado_dir), _params(params)
    fondo = ram.exigir_fondo()
    senal = energia.exigir_senal()
    if not desp.en_canonico(desp.estado())["ok"]:
        raise RuntimeError("el target no está en su estado canónico antes de inyectar")
    ctl.guardar_params(d, p)
    registro = {
        "run_id": run_id, "averia_id": AVERIA_ID, "nombre": NOMBRE,
        "cluster": CLUSTER, "namespace": NAMESPACE, "workload": WORKLOAD, "params": p,
        "antes": {**dem.efecto_cpu(), **senal}, "clients_antes": ctl.metricas_clients(),
        "fondo": ram.fondo_resumen(fondo), "t_inject": dem.ahora_iso(),
    }
    r = desp.desplegar(imagen=p["imagen"])
    registro["despliegue"] = {k: r.get(k) for k in ("parche", "destino", "ok", "tardo_s", "coincide")}
    registro["revision_fog"] = (r.get("estado") or {}).get("fog", {}).get("revision")
    with open(d / energia.FICHERO_REGISTRO, "a", encoding="utf-8") as f:
        f.write(json.dumps(registro, ensure_ascii=False) + "\n")
    if not r["ok"]:
        raise RuntimeError(f"la versión nueva no quedó desplegada en {r['tardo_s']} s: "
                           f"{json.dumps(r.get('coincide'))}")
    return registro


def verificar_activa(estado_dir=None) -> dict:
    p = ctl.leer_params(_d(estado_dir), PARAMS_POR_DEFECTO)
    e = desp.estado()
    c = desp.coincide(e, p["imagen"], desp.CPU_LIMITE_CANONICO_M)
    fondo = dem.FONDO.presencia()
    return {"ok": c["en_vigor"] and fondo["presente"],
            "evidencia": {"despliegue": c, "fondo": ram.fondo_resumen(fondo),
                          "clients": ctl.metricas_clients(), **energia.lectura()}}


def revert(estado_dir=None) -> str:
    """Para la demanda de fondo y vuelve al estado canónico. Idempotente."""
    if estado_dir is not None:
        dem.FONDO.copiar_registro(_d(estado_dir))
    try:
        pids = dem.FONDO.parar()
    finally:
        r = desp.restaurar()
    partes = [f"demanda de fondo detenida (pids {pids})" if pids else "no había demanda de fondo",
              f"target devuelto al estado canónico en {r.get('tardo_s')} s" if r.get("cambio")
              else ("target ya canónico" if r.get("ok") else "")]
    if not r.get("ok"):
        partes.append(f"TARGET NO RESTAURADO: {json.dumps(r.get('coincide'))}")
    return "s55: " + " · ".join(x for x in partes if x)


def verificar_retirada(estado_dir=None) -> dict:
    """Retirada = sin demanda de fondo y el target entero en su estado canónico."""
    a = dem.FONDO.esperar_ausencia()
    e = desp.estado()
    c = desp.en_canonico(e)
    return {"ok": a["ok"] and c["ok"] and c["pods_viejos_borrandose"] == 0,
            "evidencia": {"fondo": a, "despliegue": c, "pods": e["pods"],
                          "target": energia.lectura()}}


if __name__ == "__main__":
    sys.exit(energia.cli(sys.modules[__name__]))
