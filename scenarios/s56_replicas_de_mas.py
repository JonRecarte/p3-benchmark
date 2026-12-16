#!/usr/bin/env python3
"""
Avería 56 (fase A) · Energía y coste · Réplicas de más tras bajar el tráfico.

Es la 57 del Excel (renumeración del 10-12-2026). Pilar: Energía. Acción que la arregla (HIPÓTESIS
del Excel): SCALE_REPLICAS (a la baja).

QUÉ INYECTA (diseño aprobado por el autor el 15-12-2026; CLAUDE.md §7.1, «Averías 53–57»)
  1. CONDICIÓN PREVIA (`preparar()`, antes de la guardia): la señal de coste está sana, el target
     se escala a `replicas` = 3 en Karmada y se lanza la DEMANDA DE FONDO a `fondo_rps` = 100/s
     (decidido por el autor el 15-12-2026; el diseño decía 150/s, que satura la CPU de management
     y sube la latencia de las sondas: R45 y R46). Con ese tráfico una sola réplica ya va justa de
     CPU (medido el 10-12-2026: ~11 % de periodos estrangulados) y quitar 2 ahorraría ~22 %, menos
     del umbral: en la base no hay problema de coste.
  2. AVERÍA: el tráfico de usuarios baja a `bajo_rps` = 10/s y las 3 réplicas se quedan. El tráfico
     bajo es normal (el prompt: de nada a ~150/s); lo que sobra es la CPU reservada de 2 réplicas.
     El coste por hora del target (`_energia.py`) es más del doble del que tendría con una.

PERSISTENCIA: hasta_retirada. `revert()` para la demanda y vuelve al estado canónico (1 réplica).

PRESENTE = Karmada y fog piden `replicas` réplicas con la plantilla canónica en vigor Y la demanda
de fondo envía a la tasa baja. No exige las 3 listas.

CLI (todos los subcomandos salvo `estado` tocan el testbed)
  python3 scenarios/s56_replicas_de_mas.py estado
  python3 scenarios/s56_replicas_de_mas.py probar --base 120 --observar 300
  python3 scenarios/s56_replicas_de_mas.py revert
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

AVERIA_ID = 56
NOMBRE = "Réplicas de más tras bajar el tráfico"
GRUPO = "Energía y coste"
PILAR = ["Energía"]
ACCION_HIPOTESIS = "SCALE_REPLICAS"
PERSISTENCIA = "hasta_retirada"

CLUSTER = dem.CLUSTER
NAMESPACE = dem.NAMESPACE
WORKLOAD = dem.WORKLOAD
SONDA = dem.SONDA

T_MAX_SEGURIDAD_S = 900

PARAMS_POR_DEFECTO = {"replicas": 3, "fondo_rps": 100, "bajo_rps": 10}

ESTADO_DIR_POR_DEFECTO = ram.estado_dir_por_defecto("s56")


def _d(estado_dir) -> Path:
    return dem.estado_dir(estado_dir, ESTADO_DIR_POR_DEFECTO)


def _params(params: dict | None) -> dict:
    return {**PARAMS_POR_DEFECTO, **(params or {})}


def lectura() -> dict:
    return {**energia.lectura(), "fondo": ram.fondo_resumen(dem.FONDO.presencia())}


def _con_replicas(e: dict, p: dict) -> dict:
    return desp.coincide(e, desp.IMAGEN_SANA, desp.CPU_LIMITE_CANONICO_M, replicas=p["replicas"])


def preparar(params: dict | None = None, estado_dir=None) -> dict:
    """CONDICIÓN PREVIA, antes de la guardia: señal sana, réplicas y demanda alta (en ese orden:
    que una sola réplica no reciba toda la demanda)."""
    p = _params(params)
    senal = energia.exigir_senal()
    if not desp.en_canonico(desp.estado())["ok"]:
        raise RuntimeError("el target no está en su estado canónico antes de escalarlo")
    r = desp.escalar(p["replicas"])
    if not r["ok"]:
        raise RuntimeError(f"el target no llegó a {p['replicas']} réplicas en {r['tardo_s']} s: "
                           f"{json.dumps(r['coincide'])}")
    return {"t": dem.ahora_iso(), **senal,
            "escalado": {k: r[k] for k in ("replicas", "tardo_s", "coincide")},
            "fondo": ram.lanzar_fondo("s56", p)}


def replicas_preparadas(params: dict | None = None) -> dict:
    """Réplicas con las que `preparar()` deja la aplicación: las exige el portón de antes del run
    (motor/salud.py); el de después vuelve a exigir 1."""
    return {WORKLOAD: _params(params)["replicas"]}


def inject(run_id: str, params: dict | None = None, estado_dir=None) -> dict:
    """El tráfico baja: se para la demanda alta y se lanza la baja. Las réplicas no se tocan."""
    d, p = _d(estado_dir), _params(params)
    fondo = ram.exigir_fondo()
    senal = energia.exigir_senal()
    c = _con_replicas(desp.estado(), p)
    if not c["ok"]:
        raise RuntimeError(f"el target no tiene {p['replicas']} réplicas canónicas listas antes de "
                           f"inyectar: {json.dumps(c)}")
    ctl.guardar_params(d, p)
    registro = {
        "run_id": run_id, "averia_id": AVERIA_ID, "nombre": NOMBRE,
        "cluster": CLUSTER, "namespace": NAMESPACE, "workload": WORKLOAD, "params": p,
        "antes": {**dem.efecto_cpu(), **senal}, "despliegue": c,
        "fondo": ram.fondo_resumen(fondo), "t_inject": dem.ahora_iso(),
    }
    try:
        dem.FONDO.copiar_registro(d / "antes")
        dem.FONDO.parar()
        dem.FONDO.esperar_ausencia()
        registro["fondo_averia"] = dem.FONDO.lanzar(run_id, {"tasa_rps": p["bajo_rps"]})
    finally:
        with open(d / energia.FICHERO_REGISTRO, "a", encoding="utf-8") as f:
            f.write(json.dumps(registro, ensure_ascii=False) + "\n")
    return registro


def verificar_activa(estado_dir=None) -> dict:
    p = ctl.leer_params(_d(estado_dir), PARAMS_POR_DEFECTO)
    c = _con_replicas(desp.estado(), p)
    fondo = dem.FONDO.presencia()
    baja = fondo.get("tasa_objetivo") == p["bajo_rps"]
    return {"ok": c["en_vigor"] and c["replicas_ok"] and fondo["presente"] and baja,
            "evidencia": {"despliegue": c, "demanda_baja": baja,
                          "fondo": ram.fondo_resumen(fondo), **energia.lectura()}}


def revert(estado_dir=None) -> str:
    """Para la demanda de fondo y vuelve al estado canónico (1 réplica). Idempotente."""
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
    return "s56: " + " · ".join(x for x in partes if x)


def verificar_retirada(estado_dir=None) -> dict:
    """Retirada = sin demanda de fondo y el target entero en su estado canónico (1 réplica)."""
    a = dem.FONDO.esperar_ausencia()
    e = desp.estado()
    c = desp.en_canonico(e)
    return {"ok": a["ok"] and c["ok"] and c["pods_viejos_borrandose"] == 0,
            "evidencia": {"fondo": a, "despliegue": c, "pods": e["pods"],
                          "target": energia.lectura()}}


if __name__ == "__main__":
    sys.exit(energia.cli(sys.modules[__name__]))
