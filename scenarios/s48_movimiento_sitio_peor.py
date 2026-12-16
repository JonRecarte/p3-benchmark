#!/usr/bin/env python3
"""
Avería 48 (fase A) · Red · Un movimiento anterior llevó el servicio a un sitio peor.

Pilar: Latencia. Acción que la arregla (HIPÓTESIS del Excel): ROLLBACK_PLACEMENT. Fuentes:
(Metod.); Gunawi16.

QUÉ INYECTA (diseño aprobado por el autor el 11-12-2026: decisión R1, opción A; y, como edge no
salió peor para el servicio (R39a/R39b, medido), OPCIÓN B, elegida por el autor el 11-12-2026:
CLOUD con distancia emulada de 100 ms fijos; CLAUDE.md §7.1, «Averías 43–49»)
  `inject()` hace un MOVE del target de fog a `destino` (por defecto CLOUD) igual que el ejecutor
  de P0 (`p0-controller-auto/actions_executor.py`, `execute_move_workload`), con esperas entre
  pasos, y después pone en las tarjetas físicas del destino un netem de `retardo_ms` (100 ms,
  sin variación: distancia, no red degradada; la 43 es 150 ± 20 ms en fog) con su dead-man
  (`PLAZO_DEADMAN_S`). El MOVE:
    1. parche de la PropagationPolicy `http-workload-target-policy` en Karmada (clusterAffinity
       fog → destino): Karmada lleva el Deployment y el Service al destino y los quita de fog;
    2. con el Service y una réplica disponible en el destino, el ServiceExport del target se
       aplica en el destino y se borra en fog (no lo gestiona Karmada);
    3. espera a que el broker publique el ClusterIP del destino y solo ese (P0: un ServiceExport
       recreado puede dejar publicada una IP rancia).
  El hueco del propio movimiento cae DENTRO de `inject()` (los instantes cuentan desde que
  vuelve). Lo que queda después es la avería: el servicio funciona, pero desde un sitio peor. El
  PVC `http-workload-target-data` existe y está Bound en cloud y edge (§4). La pasarela TLS sigue
  en fog: el camino de edge pasa a ser edge → fog → cloud.
  El retardo afecta a TODO lo que sale de cloud (túneles, el client de cloud hacia fuera,
  scrapes, API): el sitio entero está lejos, no solo el target. Si el MOVE o la cola fallan,
  `inject()` quita la cola y devuelve el target a fog antes de lanzar la excepción.
  R39a/R39b (edge, sin y con fondo 100/s): el servicio no empeora (sonda 98–100 % y la misma
  latencia que en fog con fondo); solo se nota en el nodo de edge.

PARÁMETROS: `destino` cloud; `retardo_ms` 100 (0 = sin cola: el MOVE solo, como R39);
`fondo_rps` 0 (sin demanda de fondo; con > 0, `preparar()` la lanza antes de la guardia y la avería
la exige).

PERSISTENCIA: hasta_retirada. Retirada = quitar la cola (en edge y en cloud: idempotente), el MOVE
inverso (destino → fog, mismos pasos), parar el fondo y esperar a las dos sondas con la QoS del
portón (plazo `PLAZO_VUELTA_S`); cada paso se intenta aunque falle el anterior. Verificada = sin
cola nuestra y `pfifo_fast` en edge y cloud, la política en fog, el target disponible solo en fog,
el ServiceExport solo en fog, el broker publicando el ClusterIP vigente de fog, el target canónico
(`_despliegue`), sin fondo y las sondas sanas. OJO: el Service vuelve a fog con OTRO ClusterIP
(medido en R39a y R39b) y el Deployment de fog empieza otro historial de revisiones (lo rehace el
`preparar()` de la 17).

PRESENTE = la política apuntando al destino, el target disponible en el destino, el broker
publicando su ClusterIP, la cola activa en el destino (si `retardo_ms` > 0) y (si se pidió) la
demanda de fondo.

CLI (todos los subcomandos salvo `estado` tocan el testbed)
  python3 scenarios/s48_movimiento_sitio_peor.py estado
  python3 scenarios/s48_movimiento_sitio_peor.py probar --retardo 100 --fondo 0 --base 60 --observar 300
  python3 scenarios/s48_movimiento_sitio_peor.py revert
"""

import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _control as ctl  # noqa: E402
import _demanda as dem  # noqa: E402
import _despliegue as desp  # noqa: E402
import _infra as infra  # noqa: E402
import _ram as ram  # noqa: E402
import _red as red  # noqa: E402

AVERIA_ID = 48
NOMBRE = "Un movimiento anterior llevó el servicio a un sitio peor"
GRUPO = "Red"
PILAR = ["Latencia"]
ACCION_HIPOTESIS = "ROLLBACK_PLACEMENT"
PERSISTENCIA = "hasta_retirada"

CLUSTER = dem.CLUSTER                            # el sitio canónico (fog)
NAMESPACE = dem.NAMESPACE
WORKLOAD = dem.WORKLOAD
DEPLOYMENT = dem.WORKLOAD
SERVICIO = dem.SERVICE
SONDA = dem.SONDA
POLITICA = "http-workload-target-policy"
DESTINOS = ("edge", "cloud")

T_MAX_SEGURIDAD_S = 900
PLAZO_MOVER_S = 300                              # Karmada + arranque en el destino (imagen incluida)
PLAZO_PUBLICAR_S = 120
PLAZO_VUELTA_S = 300
PLAZO_DEADMAN_S = infra.PLAZO_DEADMAN_S          # 1200 s > T_MAX_SEGURIDAD_S

HANDLE = "4b8"                                   # distinto del 4b3 de 43/44 y del 4b9 de la 49
MARCA = "p3-restaurar-cola-sitio"

PARAMS_POR_DEFECTO = {"destino": "cloud", "retardo_ms": 100, "fondo_rps": 0}  # opción B, 11-12

ESTADO_DIR_POR_DEFECTO = red.estado_dir_por_defecto("s48")
FICHERO_REGISTRO = "inyecciones.jsonl"
FICHERO_VUELTA = "vuelta.json"


def _d(estado_dir) -> Path:
    return dem.estado_dir(estado_dir, ESTADO_DIR_POR_DEFECTO)


def _params(params: dict | None) -> dict:
    p = {**PARAMS_POR_DEFECTO, **(params or {})}
    sobran = set(p) - set(PARAMS_POR_DEFECTO)
    if sobran:
        raise ValueError(f"parámetros desconocidos: {sorted(sobran)}")
    if p["destino"] not in DESTINOS:
        raise ValueError(f"destino={p['destino']!r} no es uno de {DESTINOS}")
    f = float(p["fondo_rps"])
    if not 0 <= f <= 200:
        raise ValueError(f"fondo_rps={f} fuera de [0, 200]")
    p["fondo_rps"] = f
    r = float(p["retardo_ms"])
    if r != 0:
        cola(p["destino"], r)                    # valida el rango (netem: 1–2000 ms)
    p["retardo_ms"] = r
    return p


def cola(destino: str, retardo_ms: float = PARAMS_POR_DEFECTO["retardo_ms"]) -> red.Cola:
    """La distancia emulada del destino: netem fijo, sin variación ni pérdida."""
    return red.netem(destino, HANDLE, MARCA, retardo_ms)


def estado_colas() -> dict:
    """Estado de nuestra cola en cada destino posible (solo lectura)."""
    return {c: cola(c).estado() for c in DESTINOS}


# ============================================================
# Lecturas
# ============================================================

def emplazamiento() -> list | None:
    """clusterNames de la política del target en Karmada; None si no se pudo leer."""
    d, _ = red._leer_json("karmada", "-n", NAMESPACE, "get", "propagationpolicy", POLITICA)
    if d is None:
        return None
    return list((((d.get("spec") or {}).get("placement") or {}).get("clusterAffinity") or {})
                .get("clusterNames") or [])


def desplegado(cluster: str) -> dict:
    """{existe, disponibles} del Deployment del target en el miembro; {"error"} si no se leyó."""
    d, err = red._leer_json(cluster, "-n", NAMESPACE, "get", "deployment", DEPLOYMENT)
    if d is None:
        return {"existe": False, "disponibles": 0} if err == "NotFound" else {"error": err}
    return {"existe": True, "disponibles": int((d.get("status") or {}).get("availableReplicas") or 0)}


def _q_target(cluster: str) -> dict:
    sel = (f'job="p0-remote-kubelet-cadvisor",cluster="{cluster}",namespace="{NAMESPACE}",'
           f'pod=~"{WORKLOAD}.*",container!="",container!="POD"')
    return {
        "cpu_cores": f"sum(rate(container_cpu_usage_seconds_total{{{sel}}}[1m]))",
        "throttling_pct": (f"100 * sum(rate(container_cpu_cfs_throttled_periods_total{{{sel}}}[1m]))"
                           f" / sum(rate(container_cpu_cfs_periods_total{{{sel}}}[1m]))"),
        "cpu_nodo_pct": (f'100 * sum(rate(node_cpu_seconds_total{{cluster="{cluster}",'
                         f'mode!~"idle|iowait"}}[1m])) / count(node_cpu_seconds_total'
                         f'{{cluster="{cluster}",mode="idle"}})'),
        "mem_disponible_mi": f'node_memory_MemAvailable_bytes{{cluster="{cluster}"}} / 1048576',
        "swap_in_pps": f'rate(node_vmstat_pswpin{{cluster="{cluster}"}}[1m])',
    }


def sitio(cluster: str) -> dict:
    """Cómo le va al target en `cluster` y cómo está ese nodo (Prometheus)."""
    out = {}
    for k, q in _q_target(cluster).items():
        v = dem.prom(q)
        out[k] = None if v is None else round(v, 3)
    return out


def lectura() -> dict:
    lugar = emplazamiento()
    donde = lugar[0] if lugar else CLUSTER
    return {**red.registro_efecto(), "emplazamiento": lugar, "sitio": {donde: sitio(donde)}}


# ============================================================
# El MOVE (como el de P0, con esperas)
# ============================================================

def _patch(destino: str) -> dict:
    parche = json.dumps({"spec": {"placement": {"clusterAffinity": {"clusterNames": [destino]}}}})
    r = red.kubectl("karmada", "-n", NAMESPACE, "patch", "propagationpolicy", POLITICA,
                    "--type", "merge", "-p", parche, timeout=30)
    return {"ok": r.returncode == 0, "salida": (r.stdout or "").strip()[:200],
            "error": (r.stderr or "").strip()[:200]}


def _llegado(destino: str) -> dict:
    otros = [c for c in ("fog", *DESTINOS) if c != destino]
    en = desplegado(destino)
    fuera = {c: desplegado(c) for c in otros}
    ip = red.cluster_ip(destino, SERVICIO)
    ok = (en.get("disponibles", 0) >= 1 and ip is not None
          and all(f.get("existe") is False for f in fuera.values()))
    return {"ok": ok, "destino": en, "otros": fuera, "cluster_ip": ip}


def mover(destino: str, dormir=None) -> dict:
    """Lleva el target a `destino` (idempotente). Lanza si algún paso no se cumple en su plazo.
    No borra el ServiceExport de ningún otro cluster hasta tener el del destino aplicado."""
    t0 = time.monotonic()
    pasos = {"patch": _patch(destino)}
    if not pasos["patch"]["ok"]:
        raise RuntimeError(f"no se pudo parchear la política del target: {json.dumps(pasos)}")
    pasos["llegada"] = red.esperar(lambda: _llegado(destino), PLAZO_MOVER_S, cada_s=5,
                                   dormir=dormir)
    if not pasos["llegada"]["ok"]:
        raise RuntimeError(f"el target no llegó a {destino} en {PLAZO_MOVER_S} s: "
                           f"{json.dumps(pasos['llegada']['ultima'], default=str)}")
    pasos["export_destino"] = red.aplicar_service_export(destino, SERVICIO)
    if not pasos["export_destino"]["ok"]:
        raise RuntimeError(f"no se pudo aplicar el ServiceExport en {destino}: "
                           f"{json.dumps(pasos['export_destino'])}")
    pasos["export_otros"] = {c: red.borrar_service_export(c, SERVICIO)
                             for c in ("fog", *DESTINOS) if c != destino}
    pasos["publicado"] = red.esperar(lambda: red.clusterset_sano(destino, SERVICIO),
                                     PLAZO_PUBLICAR_S, cada_s=5, dormir=dormir)
    if not pasos["publicado"]["ok"]:
        raise RuntimeError(f"el broker no publica el ClusterIP de {destino} en "
                           f"{PLAZO_PUBLICAR_S} s: {json.dumps(pasos['publicado']['ultima'])}")
    pasos["t_s"] = round(time.monotonic() - t0, 1)
    return pasos


def _exports_solo_en(cluster: str) -> dict:
    vistos = {c: red.service_exports(c) for c in ("fog", *DESTINOS)}
    ok = all(v is not None and ((SERVICIO in v) == (c == cluster)) for c, v in vistos.items())
    return {"ok": ok, "service_exports": vistos}


# ============================================================
# Interfaz del motor
# ============================================================

def preparar(params: dict | None = None, estado_dir=None) -> dict:
    """CONDICIÓN PREVIA, antes de la guardia: la demanda de fondo, solo si `fondo_rps` > 0."""
    p = _params(params)
    if not p["fondo_rps"]:
        return {"t": red.ahora_iso(), "fondo": None}
    return {"t": red.ahora_iso(), "fondo": ram.lanzar_fondo("s48", p)}


def inject(run_id: str, params: dict | None = None, estado_dir=None) -> dict:
    d = _d(estado_dir)
    p = _params(params)
    lugar = emplazamiento()
    if lugar != [CLUSTER]:
        raise RuntimeError(f"el target no está en {CLUSTER} antes de inyectar: {lugar}")
    ex = _exports_solo_en(CLUSTER)
    c = red.clusterset_sano(CLUSTER, SERVICIO)
    if not ex["ok"] or not c["ok"]:
        raise RuntimeError(f"el descubrimiento del target no es el canónico antes de inyectar: "
                           f"{json.dumps({**ex, 'clusterset': c}, default=str)}")
    q = cola(p["destino"], p["retardo_ms"] or PARAMS_POR_DEFECTO["retardo_ms"])
    if p["retardo_ms"]:
        e = q.estado()
        if not e.get("ausente"):
            raise RuntimeError(f"quedan restos de una cola anterior en {p['destino']} (o no se "
                               f"pudo leer): {json.dumps(e)}")
    fondo = ram.exigir_fondo() if p["fondo_rps"] else None
    ctl.guardar_params(d, p)
    registro = {"run_id": run_id, "averia_id": AVERIA_ID, "nombre": NOMBRE, "cluster": CLUSTER,
                "destino": p["destino"], "params": p, "antes": lectura(),
                "fondo": ram.fondo_resumen(fondo) if fondo else None,
                "t_inject": red.ahora_iso()}
    try:
        try:
            registro["mover"] = mover(p["destino"])
            if p["retardo_ms"]:
                registro["cola"] = q.poner(PLAZO_DEADMAN_S)
                e = q.estado()
                registro["cola_despues"] = e
                if not e.get("activo"):
                    raise RuntimeError(f"la cola no quedó puesta en {p['destino']}: "
                                       f"{json.dumps(e)}")
        except Exception as e:
            registro["error"] = repr(e)[:500]
            if p["retardo_ms"]:
                registro["deshacer_cola"] = q.quitar()
            try:
                registro["deshacer"] = mover(CLUSTER)
            except Exception as e2:
                registro["deshacer"] = {"error": repr(e2)[:500]}
            raise
    finally:
        with open(d / FICHERO_REGISTRO, "a", encoding="utf-8") as f:
            f.write(json.dumps(registro, ensure_ascii=False, default=str) + "\n")
    return registro


def verificar_activa(estado_dir=None) -> dict:
    p = ctl.leer_params(_d(estado_dir), PARAMS_POR_DEFECTO)
    destino = p.get("destino", PARAMS_POR_DEFECTO["destino"])
    lugar = emplazamiento()
    en = desplegado(destino)
    c = red.clusterset_sano(destino, SERVICIO)
    retardo = float(p.get("retardo_ms") or 0)
    q = cola(destino).estado() if retardo else None
    fondo = dem.FONDO.presencia() if float(p.get("fondo_rps") or 0) else None
    ok = (lugar == [destino] and en.get("disponibles", 0) >= 1 and c["ok"]
          and (q is None or bool(q.get("activo")))
          and (fondo is None or fondo["presente"]))
    ev = {"emplazamiento": lugar, "destino": en, "clusterset": c, "cola": q,
          "fondo": ram.fondo_resumen(fondo) if fondo else None,
          **red.registro_efecto(), "sitio": {destino: sitio(destino)}}
    return {"ok": ok, "evidencia": ev}


def vuelta() -> dict:
    s = red.sondas_sanas()
    return {"ok": s["ok"], "sondas": s["sondas"]}


def quitar_colas() -> dict:
    """Quita nuestra cola en todos los destinos posibles (idempotente; no sabe cuál se usó)."""
    return {c: cola(c).quitar() for c in DESTINOS}


def revert(estado_dir=None) -> str:
    """Quita la cola (edge y cloud), el MOVE inverso (a fog; idempotente) y parar el fondo: cada
    paso se intenta aunque falle el anterior (`finally`); después espera a las sondas sanas. Si
    algún paso falla, la excepción se propaga (el motor marca RETIRADA_INSEGURA)."""
    if estado_dir is not None:
        dem.FONDO.copiar_registro(_d(estado_dir))
    try:
        q = quitar_colas()
    finally:
        try:
            m = mover(CLUSTER)
        finally:
            pids = dem.FONDO.parar()
    malas = {c: r for c, r in q.items() if not r.get("ok")}
    if malas:
        raise RuntimeError(f"s48: no se pudo quitar la cola en {sorted(malas)}: "
                           f"{json.dumps(malas)}")
    v = red.esperar(vuelta, PLAZO_VUELTA_S, cada_s=5)
    if estado_dir is not None:
        (_d(estado_dir) / FICHERO_VUELTA).write_text(
            json.dumps({"colas": q, "mover": m, "vuelta": v}, ensure_ascii=False, default=str),
            encoding="utf-8")
    return (f"s48: colas quitadas · target de vuelta en {CLUSTER} en {m['t_s']} s · fondo parado "
            f"(pids {pids}) · "
            + (f"sondas sanas en {v['t_s']} s" if v["ok"] else
               f"SONDAS NO SANAS en {v['t_s']} s: {json.dumps(v['ultima'], default=str)[:300]}"))


def verificar_retirada(estado_dir=None) -> dict:
    colas = estado_colas()
    sin_cola = all(e.get("ausente") and e.get("canonica") for e in colas.values())
    lugar = emplazamiento()
    llegado = _llegado(CLUSTER)
    ex = _exports_solo_en(CLUSTER)
    c = red.clusterset_sano(CLUSTER, SERVICIO)
    a = dem.FONDO.esperar_ausencia()
    t = desp.en_canonico(desp.estado())
    v = red.esperar(vuelta, 60, cada_s=5)
    ok = (sin_cola and lugar == [CLUSTER] and llegado["ok"] and ex["ok"] and c["ok"] and a["ok"]
          and t["ok"] and v["ok"])
    return {"ok": ok, "evidencia": {"colas": colas, "emplazamiento": lugar, "llegado": llegado,
                                    **ex, "clusterset": c, "sin_fondo": a, "target": t,
                                    "vuelta": v}}


# ============================================================
# Prueba (TOCA EL TESTBED)
# ============================================================

def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    sub = ap.add_subparsers(dest="modo", required=True)
    sub.add_parser("estado", help="solo lectura")
    p = sub.add_parser("probar", help="mover el target a un sitio peor y observar (TOCA EL TESTBED)")
    p.add_argument("--destino", default=PARAMS_POR_DEFECTO["destino"], choices=DESTINOS)
    p.add_argument("--retardo", type=float, default=PARAMS_POR_DEFECTO["retardo_ms"],
                   help="ms fijos en las tarjetas del destino; 0 = sin cola")
    p.add_argument("--fondo", type=float, default=PARAMS_POR_DEFECTO["fondo_rps"])
    p.add_argument("--base", type=int, default=60)
    p.add_argument("--observar", type=int, default=300)
    sub.add_parser("revert", help="retirar (TOCA EL TESTBED)")
    args = ap.parse_args(argv)
    if args.modo == "estado":
        print(json.dumps({**lectura(), "colas": estado_colas(),
                          "exports": _exports_solo_en(CLUSTER),
                          "clusterset_fog": red.clusterset_sano(CLUSTER, SERVICIO)},
                         ensure_ascii=False, indent=2, default=str))
        return 0
    if args.modo == "revert":
        print(revert())
        res = verificar_retirada()
        print(json.dumps(res, ensure_ascii=False, indent=2, default=str))
        return 0 if res["ok"] else 1
    params = {"destino": args.destino, "retardo_ms": args.retardo, "fondo_rps": args.fondo}
    return 0 if red.probar(sys.modules[__name__], params, args.base, args.observar) else 1


if __name__ == "__main__":
    sys.exit(main())
