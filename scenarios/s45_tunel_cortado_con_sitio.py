#!/usr/bin/env python3
"""
Avería 45 (fase A) · Red · Túnel cortado entre client y target, con sitio común posible.

Pilar: QoS. Acción que la arregla (HIPÓTESIS del Excel): MOVE_WORKLOAD. Fuentes: Alquraan18;
Uptime26.

QUÉ INYECTA (diseño aprobado por el autor el 11-12-2026; CLAUDE.md §7.1, «Averías 43–49»)
  Se corta la red ENTRE EDGE Y FOG, y solo entre ellos: en edge, una cadena de iptables propia
  (`_red.CorteNodo`, la de `_infra.Corte` en cualquier nodo) tira todo lo que LLEGA de las IPs de
  fog (192.168.0.67 y 192.168.1.12) por las tarjetas físicas. El túnel de Submariner edge ↔ fog va
  cifrado con esas IPs como extremo exterior: ninguna ida y vuelta se completa y cae entero.
  SOLO ENTRADA (R36, 11-12-2026, medido): con la regla de salida, cada paquete que edge manda a fog
  fallaba EN EL PROPIO NODO («sendmsg: operation not permitted»); el chequeo de salud de Submariner
  no lo cuenta como pérdida y el Gateway de edge seguía «connected» con el túnel roto. En una
  avería de red real los paquetes se pierden por el camino: lo que edge envía sale y nunca vuelve
  respuesta, y los dos extremos ven pérdida.
  management sigue llegando a todos los nodos (sondas, Prometheus, Karmada, SSH) y cloud ↔ fog y
  cloud ↔ edge siguen bien. Solo falla el client de edge (entra por la pasarela TLS de fog); el
  client de cloud y las sondas, no. Hay un sitio común: mover el target y la pasarela a cloud (que
  ven edge y cloud) lo arregla.
  Un proceso desacoplado en edge (dead-man) quita el corte a los `PLAZO_DEADMAN_S` aunque el motor
  muera. Misma cadena y marca que la 46: cada una ve los restos de la otra.

PERSISTENCIA: hasta_retirada. Retirada = quitar el corte y esperar a que vuelva el túnel (Gateway
de edge «connected» con los clusters cortados), el client de edge entregue y las dos sondas tengan
la QoS del portón (plazo `PLAZO_VUELTA_S`).

PRESENTE = las cadenas puestas en edge, su dead-man vivo y el túnel de edge con fog no
«connected» (si el Gateway de edge no se puede leer, cuenta el corte). Sin demanda de fondo.

Lo que se mide en R36: cuánto tarda Submariner en dar el túnel por caído y en recuperarlo, qué ve
el client de edge (DNS de Lighthouse sin destino o timeouts) y si algo más se entera.

CLI (todos los subcomandos salvo `estado` tocan el testbed)
  python3 scenarios/s45_tunel_cortado_con_sitio.py estado
  python3 scenarios/s45_tunel_cortado_con_sitio.py probar --base 60 --observar 300
  python3 scenarios/s45_tunel_cortado_con_sitio.py revert
"""

import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _control as ctl  # noqa: E402
import _demanda as dem  # noqa: E402
import _infra as infra  # noqa: E402
import _red as red  # noqa: E402

AVERIA_ID = 45
NOMBRE = "Túnel cortado entre client y target, con sitio común posible"
GRUPO = "Red"
PILAR = ["QoS"]
ACCION_HIPOTESIS = "MOVE_WORKLOAD"
PERSISTENCIA = "hasta_retirada"

CLUSTER = dem.CLUSTER                            # donde vive el target (fog)
NODO_CORTE = "edge"                              # donde va el corte (el client de edge)
NAMESPACE = dem.NAMESPACE
WORKLOAD = dem.WORKLOAD
SONDA = dem.SONDA

T_MAX_SEGURIDAD_S = 900
PLAZO_DEADMAN_S = infra.PLAZO_DEADMAN_S          # 1200 s > T_MAX_SEGURIDAD_S
PLAZO_EFECTO_S = 60                              # Submariner tiene que dar el túnel por caído
PLAZO_VUELTA_S = 300

CADENA = "P3-ENLACE"                             # la misma que la 46
MARCA = "p3-restaurar-tunel"
CORTADOS = ("fog",)

PARAMS_POR_DEFECTO = {}

ESTADO_DIR_POR_DEFECTO = red.estado_dir_por_defecto("s45")
FICHERO_REGISTRO = "inyecciones.jsonl"
FICHERO_VUELTA = "vuelta.json"


def corte(cortados: tuple = CORTADOS) -> red.CorteNodo:
    ips = [ip for c in cortados for ip in red.IPS[c]]
    entrada, _ = red.reglas_aislar(ips)          # solo entrada: ver el docstring (R36)
    return red.CorteNodo(NODO_CORTE, CADENA, entrada, None, MARCA)


def _d(estado_dir) -> Path:
    return dem.estado_dir(estado_dir, ESTADO_DIR_POR_DEFECTO)


def _params(params: dict | None) -> dict:
    p = {**PARAMS_POR_DEFECTO, **(params or {})}
    sobran = set(p) - set(PARAMS_POR_DEFECTO)
    if sobran:
        raise ValueError(f"parámetros desconocidos: {sorted(sobran)}")
    return p


def lectura() -> dict:
    """Sondas, clients y los túneles que ve edge."""
    return {**red.registro_efecto(), "tuneles_edge": red.tuneles(NODO_CORTE)}


def _caidos(t: dict, cortados: tuple) -> bool | None:
    """¿Todos los túneles de edge con `cortados` fuera de «connected»? None si no se pudo leer."""
    if "error" in t:
        return None
    return all((t.get(c) or {}).get("estado") != "connected" for c in cortados)


def _conectados(t: dict, cortados: tuple) -> bool:
    return "error" not in t and all((t.get(c) or {}).get("estado") == "connected"
                                    for c in cortados)


# ============================================================
# Piezas compartidas con la 46
# ============================================================

def esperar_efecto(cortados: tuple, plazo_s: float = PLAZO_EFECTO_S, cada_s: float = 3) -> dict:
    """Submariner da por caídos los túneles de edge con `cortados` dos lecturas seguidas."""
    t0, seguidas, t = time.monotonic(), 0, {}
    while time.monotonic() - t0 < plazo_s:
        t = red.tuneles(NODO_CORTE)
        seguidas = seguidas + 1 if _caidos(t, cortados) else 0
        if seguidas >= 2:
            return {"ok": True, "t_s": round(time.monotonic() - t0, 1), "tuneles": t}
        time.sleep(cada_s)
    return {"ok": False, "t_s": round(time.monotonic() - t0, 1), "tuneles": t}


def inyectar(ident: tuple, run_id: str, p: dict, d: Path, cortados: tuple) -> dict:
    c = corte(cortados)
    antes = c.estado()
    if not antes.get("ausente"):
        raise RuntimeError(f"quedan restos de un corte anterior en edge: {json.dumps(antes)}")
    t = red.tuneles(NODO_CORTE)
    if not _conectados(t, cortados):
        raise RuntimeError(f"los túneles de edge con {cortados} no están conectados antes de "
                           f"inyectar: {json.dumps(t)}")
    ctl.guardar_params(d, p)
    registro = {"run_id": run_id, "averia_id": ident[0], "nombre": ident[1],
                "cluster": NODO_CORTE, "cortados": list(cortados), "params": p,
                "antes": lectura(), "t_inject": red.ahora_iso()}
    try:
        registro["corte"] = c.cortar(PLAZO_DEADMAN_S)
        registro["efecto"] = esperar_efecto(cortados)
        if not registro["efecto"]["ok"]:
            registro["deshacer"] = c.quitar()
            raise RuntimeError(f"Submariner no dio por caído el túnel de edge con {cortados} en "
                               f"{PLAZO_EFECTO_S} s: deshecho")
    finally:
        with open(d / FICHERO_REGISTRO, "a", encoding="utf-8") as f:
            f.write(json.dumps(registro, ensure_ascii=False, default=str) + "\n")
    return registro


def presencia(cortados: tuple) -> dict:
    e = corte(cortados).estado()
    lec = lectura()
    caidos = _caidos(lec["tuneles_edge"], cortados)
    return {"ok": bool(e.get("activo")) and caidos is not False,
            "evidencia": {"corte": e, **lec}}


def vuelta(cortados: tuple) -> dict:
    """Túneles de edge conectados, el client de edge entregando y las sondas sanas."""
    t = red.tuneles(NODO_CORTE)
    s = red.sondas_sanas()
    edge = ctl.metricas_client("edge")
    ok_edge = (edge.get("ok_por_s") or 0) > 0
    return {"ok": _conectados(t, cortados) and s["ok"] and ok_edge, "tuneles": t,
            "sondas": s["sondas"], "client_edge": edge}


def retirar(clave: str, cortados: tuple, estado_dir=None) -> str:
    q = corte(cortados).quitar()
    if not q["ok"]:
        raise RuntimeError(f"{clave}: no se pudo quitar el corte de edge: {json.dumps(q)}")
    v = red.esperar(lambda: vuelta(cortados), PLAZO_VUELTA_S, cada_s=5)
    if estado_dir is not None:
        (dem.estado_dir(estado_dir, ESTADO_DIR_POR_DEFECTO) / FICHERO_VUELTA).write_text(
            json.dumps(v, ensure_ascii=False, default=str), encoding="utf-8")
    return (f"{clave}: corte de edge quitado (intentos {q['intentos']}) · "
            + (f"de vuelta en {v['t_s']} s" if v["ok"] else
               f"NO HA VUELTO en {v['t_s']} s: {json.dumps(v['ultima'], default=str)[:400]}"))


def retirada(cortados: tuple) -> dict:
    e = corte(cortados).estado()
    v = red.esperar(lambda: vuelta(cortados), 60, cada_s=5)
    return {"ok": bool(e.get("ausente")) and v["ok"], "evidencia": {"corte": e, "vuelta": v}}


# ============================================================
# Interfaz del motor
# ============================================================

def inject(run_id: str, params: dict | None = None, estado_dir=None) -> dict:
    return inyectar((AVERIA_ID, NOMBRE), run_id, _params(params), _d(estado_dir), CORTADOS)


def verificar_activa(estado_dir=None) -> dict:
    return presencia(CORTADOS)


def revert(estado_dir=None) -> str:
    """Quita el corte (y su dead-man) y espera a que vuelva el túnel. Idempotente."""
    return retirar("s45", CORTADOS, estado_dir)


def verificar_retirada(estado_dir=None) -> dict:
    return retirada(CORTADOS)


# ============================================================
# Prueba (TOCA EL TESTBED)
# ============================================================

def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    sub = ap.add_subparsers(dest="modo", required=True)
    sub.add_parser("estado", help="solo lectura")
    p = sub.add_parser("probar", help="cortar edge ↔ fog y observar (TOCA EL TESTBED)")
    p.add_argument("--base", type=int, default=60)
    p.add_argument("--observar", type=int, default=300)
    sub.add_parser("revert", help="retirar (TOCA EL TESTBED)")
    args = ap.parse_args(argv)
    if args.modo == "estado":
        print(json.dumps({"corte": corte().estado(), **lectura()}, ensure_ascii=False, indent=2,
                         default=str))
        return 0
    if args.modo == "revert":
        print(revert())
        res = verificar_retirada()
        print(json.dumps(res, ensure_ascii=False, indent=2, default=str))
        return 0 if res["ok"] else 1
    return 0 if red.probar(sys.modules[__name__], None, args.base, args.observar) else 1


if __name__ == "__main__":
    sys.exit(main())
