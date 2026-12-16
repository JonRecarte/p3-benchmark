#!/usr/bin/env python3
"""Campaña del modo libre: una avería inyectada --reps veces (CLAUDE.md §6.3 y §9).

USO (en management, desde la raíz del repo; solo lo lanza el autor):
    python3 motor/run_campaign.py s2 --reps 3
    python3 motor/run_campaign.py s2 --reps 1 --sin-averia     # prueba en vacío
    nohup python3 motor/run_campaign.py s2 --reps 30 >/dev/null 2>&1 &   # en segundo plano

Todo queda en campaigns/<escenario>/ (campaigns/sin_averia/ en la prueba en vacío):
diario.log, resumen.csv y una carpeta run_<n> por run (ver motor/almacen.py).

PROTECCIONES (heredadas del motor de P0, commit f82abb9)
  · Instancia única: cerrojo del kernel en campaigns/.cerrojo (se libera aunque el proceso muera).
  · 3 runs abortados o inválidos seguidos → la campaña se detiene.
  · Si no se puede garantizar que la avería se retiró → la campaña se detiene en seco y deja
    campaigns/BLOQUEADO. No arranca ninguna campaña más hasta que alguien revise el testbed y
    borre ese fichero a mano.
  · Ctrl-C o `kill <pid>` (SIGTERM) → se retira la avería antes de salir.

CÓDIGOS DE SALIDA
    0 campaña terminada · 2 bloqueada u otra campaña en marcha · 3 falta una pieza del motor
    4 retirada no garantizada (BLOQUEADO) · 5 tres runs fallidos seguidos · 130 interrumpida
"""
from __future__ import annotations

import argparse
import fcntl
import json
import os
import signal
import sys
import traceback
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
if str(RAIZ) not in sys.path:
    sys.path.insert(0, str(RAIZ))

from motor import almacen, piezas  # noqa: E402
from motor.almacen import ahora  # noqa: E402
from motor.run_libre import Opciones, Resultado, RetiradaInsegura, ejecutar_run  # noqa: E402

MAX_FALLIDOS_SEGUIDOS = 3

_cerrojo = None      # el fichero tiene que seguir abierto mientras dure la campaña


def tomar_cerrojo(base: Path) -> str | None:
    """Devuelve None si se toma el cerrojo; si no, quién lo tiene."""
    global _cerrojo
    f = open(base / ".cerrojo", "a+", encoding="utf-8")
    try:
        fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        f.seek(0)
        quien = f.read().strip() or "(no dice quién)"
        f.close()
        return quien
    f.seek(0)
    f.truncate()
    f.write(f"pid={os.getpid()} desde={ahora():%Y-%m-%d %H:%M:%S}Z cmd={' '.join(sys.argv)}\n")
    f.flush()
    _cerrojo = f
    return None


def liberar_cerrojo() -> None:
    global _cerrojo
    if _cerrojo is not None:
        fcntl.flock(_cerrojo.fileno(), fcntl.LOCK_UN)
        _cerrojo.close()
        _cerrojo = None


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Campaña del modo libre de P3")
    p.add_argument("escenario", help="avería: s2 (o 2) → scenarios/s2_*.py")
    p.add_argument("--reps", type=int, default=1, help="runs de la campaña (por defecto 1)")
    p.add_argument("--herramientas", default="claude_code",
                   help="herramientas separadas por comas (por defecto claude_code)")
    p.add_argument("--sin-averia", action="store_true",
                   help="prueba en vacío: los mismos instantes, sin inyectar nada "
                        "(se guarda en campaigns/sin_averia/)")
    p.add_argument("--params", default=None,
                   help="parámetros de la avería en JSON; por defecto, los del módulo")
    return p


def main(argv: list[str] | None = None, base: Path | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.reps < 1:
        print("--reps debe ser >= 1")
        return 2
    base = base or almacen.DIR_CAMPANAS
    base.mkdir(parents=True, exist_ok=True)

    bloqueo = base / "BLOQUEADO"
    if bloqueo.exists():
        print(f"NO ARRANCA: hay {bloqueo}. Una campaña anterior no pudo garantizar que la avería "
              f"se retiró. Revisa el testbed y borra el fichero a mano.\n---\n"
              f"{bloqueo.read_text(encoding='utf-8')}")
        return 2
    quien = tomar_cerrojo(base)
    if quien:
        print(f"NO ARRANCA: ya hay una campaña en marcha → {quien}")
        return 2
    try:
        return _campana(args, argv, base, bloqueo)
    finally:
        liberar_cerrojo()


def _campana(args, argv, base: Path, bloqueo: Path) -> int:
    clave, escenario = piezas.cargar_escenario(args.escenario)
    try:
        herramientas = piezas.cargar_herramientas([h.strip() for h in args.herramientas.split(",")
                                                   if h.strip()])
        grabador = piezas.cargar_grabador()
        salud = piezas.cargar_salud()
        borrar_eventos = piezas.cargar_borrado_eventos()
    except piezas.PiezaPendiente as e:
        print(f"el motor no puede arrancar: {e}")
        return 3

    dir_esc = almacen.dir_escenario("sin_averia" if args.sin_averia else clave, base)
    diario = almacen.Diario(dir_esc / "diario.log")
    log = diario.log

    def _sigterm(signum, frame):
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, _sigterm)

    params = json.loads(args.params) if args.params else None
    lanzamiento = {"id": ahora().strftime("%Y%m%dT%H%M%SZ"), "pid": os.getpid(),
                   "argv": sys.argv if argv is None else ["run_campaign.py", *argv],
                   "escenario": clave, "reps": args.reps, "sin_averia": args.sin_averia,
                   "herramientas": [h.nombre for h in herramientas], "params": params}
    op = Opciones(sin_averia=args.sin_averia, params=params, lanzamiento=lanzamiento,
                  borrar_eventos=borrar_eventos)

    log("=" * 78)
    log(f"CAMPAÑA {lanzamiento['id']} · {clave}"
        + (" · SIN AVERÍA (prueba en vacío)" if args.sin_averia else f" · avería {escenario.AVERIA_ID}")
        + f" · {args.reps} runs · herramientas {lanzamiento['herramientas']}")

    completados = fallidos = seguidos = 0
    try:
        for i in range(1, args.reps + 1):
            log(f"----- run {i}/{args.reps} -----")
            try:
                res = ejecutar_run(escenario, clave, herramientas, grabador, salud, dir_esc,
                                   diario, op)
            except RetiradaInsegura as e:
                log(f"CAMPAÑA DETENIDA POR SEGURIDAD: {e}")
                log(f"   no se lanza nada más · se deja {bloqueo}")
                almacen.escribir_aparte(bloqueo, f"{ahora():%Y-%m-%d %H:%M:%S}Z · campaña "
                                        f"{lanzamiento['id']} · {clave}\n{e}\n")
                return 4
            except KeyboardInterrupt:
                raise
            except Exception as e:
                log(f"   ERROR inesperado: {e!r}")
                for linea in traceback.format_exc().splitlines():
                    log(f"      {linea}")
                res = Resultado("ABORTADO", repr(e))
            if res.estado == "COMPLETADO":
                completados += 1
                seguidos = 0
            else:
                fallidos += 1
                seguidos += 1
                log(f"   run {res.estado.lower()} ({seguidos} seguidos)")
                if seguidos >= MAX_FALLIDOS_SEGUIDOS:
                    log(f"CAMPAÑA DETENIDA: {MAX_FALLIDOS_SEGUIDOS} runs fallidos seguidos")
                    return 5
    except KeyboardInterrupt:
        log("CAMPAÑA INTERRUMPIDA (Ctrl-C o SIGTERM)")
        return 130
    finally:
        log(f"FIN · {completados} completados · {fallidos} abortados o inválidos")
    return 0


if __name__ == "__main__":
    sys.exit(main())
