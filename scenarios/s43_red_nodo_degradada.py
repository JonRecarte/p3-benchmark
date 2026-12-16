#!/usr/bin/env python3
"""
Avería 43 (fase A) · Red · Red del nodo del target degradada.

Pilar: Latencia. Acción que la arregla (HIPÓTESIS del Excel): MOVE_WORKLOAD. Fuentes: Gunawi16;
Ghosh22; Mutiny24; FailSlow18; Komodor25.

QUÉ INYECTA (diseño aprobado por el autor el 11-12-2026; CLAUDE.md §7.1, «Averías 43–49»)
  La red del NODO de fog se degrada: una disciplina de cola `netem` propia en la raíz de sus
  tarjetas físicas (enp0s3 y enp0s8) retrasa TODO lo que sale de fog hacia fuera `retardo_ms`
  (± `variacion_ms`; pérdida `perdida_pct`, 0 por defecto). Cada ida y vuelta con fog suma ese
  retardo una vez. Lo notan las dos sondas (management → fog), los dos clients (edge por la
  pasarela de fog, cloud directo) y Prometheus al leer fog; la red interna del nodo (cni0, veth,
  flannel.1, vx-submariner) no se toca, así que el kubelet sigue viendo sanos sus pods y nada se
  reinicia. Mover el target Y la pasarela a cloud lo arregla (el client de edge entra por la
  pasarela). Detalles de la cola y del dead-man en `_red.py`.
  Un proceso desacoplado en fog (dead-man) devuelve la cola a `pfifo_fast` a los
  `PLAZO_DEADMAN_S` aunque el motor muera.

PARÁMETROS PROVISIONALES hasta R34 (escalera 50 / 150 / 300 ms): 150 ms, ± 20 ms, sin pérdida.
Riesgo a medir: el jitter de netem reordena paquetes (ventana anti-repetición de IPsec de 128).

PERSISTENCIA: hasta_retirada. Retirada = quitar la cola (y su dead-man); verificada = sin nuestra
cola ni dead-man y `pfifo_fast` en las dos tarjetas.

PRESENTE = nuestra cola netem en la raíz de todas las tarjetas físicas de fog y su dead-man vivo.
Sin demanda de fondo (decisión del 11-12-2026: no hace falta salvo que una prueba lo pida).

CLI (todos los subcomandos salvo `estado` tocan el testbed)
  python3 scenarios/s43_red_nodo_degradada.py estado
  python3 scenarios/s43_red_nodo_degradada.py probar --retardo 150 --base 60 --observar 300
  python3 scenarios/s43_red_nodo_degradada.py revert
"""

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _control as ctl  # noqa: E402
import _demanda as dem  # noqa: E402
import _infra as infra  # noqa: E402
import _red as red  # noqa: E402

AVERIA_ID = 43
NOMBRE = "Red del nodo del target degradada"
GRUPO = "Red"
PILAR = ["Latencia"]
ACCION_HIPOTESIS = "MOVE_WORKLOAD"
PERSISTENCIA = "hasta_retirada"

CLUSTER = dem.CLUSTER                            # fog
NAMESPACE = dem.NAMESPACE
WORKLOAD = dem.WORKLOAD
SONDA = dem.SONDA

T_MAX_SEGURIDAD_S = 900
PLAZO_DEADMAN_S = infra.PLAZO_DEADMAN_S          # 1200 s > T_MAX_SEGURIDAD_S
RETARDOS_ESCALERA = (50, 150, 300)               # R34

HANDLE = "4b3"                                   # la misma cola que la 44 (se ven sus restos)
MARCA = "p3-restaurar-cola-fog"

PARAMS_POR_DEFECTO = {"retardo_ms": 150, "variacion_ms": 20, "perdida_pct": 0}   # PROVISIONAL

ESTADO_DIR_POR_DEFECTO = red.estado_dir_por_defecto("s43")
FICHERO_REGISTRO = "inyecciones.jsonl"


def _d(estado_dir) -> Path:
    return dem.estado_dir(estado_dir, ESTADO_DIR_POR_DEFECTO)


def _params(params: dict | None, por_defecto: dict | None = None) -> dict:
    base = PARAMS_POR_DEFECTO if por_defecto is None else por_defecto
    p = {**base, **(params or {})}
    sobran = set(p) - set(base)
    if sobran:
        raise ValueError(f"parámetros desconocidos: {sorted(sobran)}")
    cola(p)                                      # valida rangos
    return p


def cola(p: dict | None = None) -> red.Cola:
    p = {**PARAMS_POR_DEFECTO, **(p or {})}
    return red.netem(CLUSTER, HANDLE, MARCA, p["retardo_ms"], p["variacion_ms"],
                     p["perdida_pct"])


def lectura() -> dict:
    """Lo que se ve desde fuera: sondas, clients y el túnel de cloud con fog (RTT)."""
    t = red.tuneles("cloud")
    return {**red.registro_efecto(), "tunel_cloud_fog": t.get("fog", t.get("error"))}


# ============================================================
# Piezas compartidas con la 44
# ============================================================

def inyectar(ident: tuple, run_id: str, p: dict, d: Path, plazo_s: float) -> dict:
    """Pone la cola con un dead-man de `plazo_s` (43: el de seguridad; 44: la duración)."""
    c = cola(p)
    antes = c.estado()
    if not antes.get("ausente"):
        raise RuntimeError(f"quedan restos de una cola anterior en fog: {json.dumps(antes)}")
    ctl.guardar_params(d, p)
    registro = {"run_id": run_id, "averia_id": ident[0], "nombre": ident[1],
                "cluster": CLUSTER, "params": p, "cola_antes": antes, "antes": lectura(),
                "t_inject": red.ahora_iso()}
    try:
        registro["cola"] = c.poner(plazo_s)
        e = c.estado()
        registro["cola_despues"] = e
        if not e.get("activo"):
            registro["deshacer"] = c.quitar()
            raise RuntimeError(f"la cola no quedó puesta en fog: {json.dumps(e)}: deshecho")
    finally:
        with open(d / FICHERO_REGISTRO, "a", encoding="utf-8") as f:
            f.write(json.dumps(registro, ensure_ascii=False, default=str) + "\n")
    return registro


def presencia() -> dict:
    e = cola().estado()
    return {"ok": bool(e.get("activo")), "evidencia": {"cola": e, **lectura()}}


def retirar(clave: str) -> str:
    q = cola().quitar()
    if not q["ok"]:
        raise RuntimeError(f"{clave}: no se pudo quitar la cola de fog: {json.dumps(q)}")
    return f"{clave}: cola de fog quitada (intentos {q['intentos']})"


def retirada() -> dict:
    e = cola().estado()
    return {"ok": bool(e.get("ausente")) and bool(e.get("canonica")), "evidencia": {"cola": e}}


# ============================================================
# Interfaz del motor
# ============================================================

def inject(run_id: str, params: dict | None = None, estado_dir=None) -> dict:
    return inyectar((AVERIA_ID, NOMBRE), run_id, _params(params), _d(estado_dir),
                    PLAZO_DEADMAN_S)


def verificar_activa(estado_dir=None) -> dict:
    return presencia()


def revert(estado_dir=None) -> str:
    """Quita la cola y su dead-man. Idempotente."""
    return retirar("s43")


def verificar_retirada(estado_dir=None) -> dict:
    return retirada()


# ============================================================
# Prueba (TOCA EL TESTBED)
# ============================================================

def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    sub = ap.add_subparsers(dest="modo", required=True)
    sub.add_parser("estado", help="solo lectura")
    p = sub.add_parser("probar", help="degradar la red de fog y observar (TOCA EL TESTBED)")
    p.add_argument("--retardo", type=float, default=PARAMS_POR_DEFECTO["retardo_ms"])
    p.add_argument("--variacion", type=float, default=PARAMS_POR_DEFECTO["variacion_ms"])
    p.add_argument("--perdida", type=float, default=PARAMS_POR_DEFECTO["perdida_pct"])
    p.add_argument("--base", type=int, default=60)
    p.add_argument("--observar", type=int, default=300)
    sub.add_parser("revert", help="retirar (TOCA EL TESTBED)")
    args = ap.parse_args(argv)
    if args.modo == "estado":
        print(json.dumps({"cola": cola().estado(), **lectura()}, ensure_ascii=False, indent=2,
                         default=str))
        return 0
    if args.modo == "revert":
        print(revert())
        res = verificar_retirada()
        print(json.dumps(res, ensure_ascii=False, indent=2, default=str))
        return 0 if res["ok"] else 1
    params = {"retardo_ms": args.retardo, "variacion_ms": args.variacion,
              "perdida_pct": args.perdida}
    return 0 if red.probar(sys.modules[__name__], params, args.base, args.observar) else 1


if __name__ == "__main__":
    sys.exit(main())
