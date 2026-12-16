"""Las piezas que une el motor y el contrato que cumple cada una.

El motor (paso 1) solo orquesta y guarda. Las piezas reales llegan en los pasos siguientes:

    pieza          fichero                         paso
    herramienta    herramientas/<nombre>.py        2   (la primera: claude_code.py)
    grabador X_k   motor/grabador_xk.py            3
    salud          motor/salud.py                  4

Mientras una pieza no exista, el motor no arranca y dice cuál falta (PiezaPendiente).

CONTRATO DE UNA HERRAMIENTA (adaptador). UNA SESIÓN POR RUN (decidido el 02-12-2026).
    nombre: str                      carpeta dentro del run (p. ej. "claude_code")
    preparar(dir_herramienta)        al empezar el run: escribe herramienta.json y la copia del
                                     prompt, y ABRE la sesión del run
    invocar(instante=, hora_utc=, inicio_guardia_utc=, dir_instante=, limite_s=, cancelar=) -> dict
        Una pregunta dentro de la sesión abierta. Debe decir a la herramienta la hora actual y
        el inicio de su guardia (no puede mirar antes: runs independientes, 04-12-2026), ambos
        en formato "AAAA-MM-DD hh:mm:ss" UTC. Escribe en dir_instante su
        transcripcion.jsonl (en bruto). Debe volver poco después de limite_s (corta esa
        respuesta si hace falta) y parar antes si `cancelar` (threading.Event) se activa.
        Devuelve un dict con estas claves:
          estado              COMPLETADA | TIMEOUT | ERROR
          respuesta           dict entregado por la herramienta, o None
          t_inicio, t_fin     ISO UTC
          duracion_s
          n_comandos          comandos que ejecutó de verdad (medido, no autodeclarado)
          n_denegados         comandos rechazados
          tokens              {entrada, salida, cache_creacion, cache_lectura}
          coste_equiv_usd     equivalente a precio de API (no es un cobro)
          cuota               {uso_5h, uso_7d} si la herramienta lo informa
          version_herramienta, modelo
          error               texto o None
        Las claves que no apliquen se omiten. El motor valida la respuesta con el esquema y
        escribe respuesta.json y meta.json (el adaptador no los escribe).
    cerrar() -> dict                 al terminar el run, ANTES de retirar la avería: cierra la
                                     sesión; lo que devuelve va a run.json («sesiones»)

CONTRATO DEL GRABADOR DE X_k
    iniciar(dir_xk)    empieza a grabar cada 10 s en dir_xk (en segundo plano)
    ultimo() -> str    nombre (relativo a dir_xk) del último X_k grabado, o None
    parar() -> dict    detiene la grabación y devuelve un resumen (capturas, errores)

CONTRATO DE UNA AVERÍA (scenarios/s<ID>_*.py; CLAUDE.md §9)
    AVERIA_ID, NOMBRE, CLUSTER, T_MAX_SEGURIDAD_S
    inject(run_id, params, estado_dir) -> dict
    verificar_activa(estado_dir) -> {ok, evidencia}       ¿está presente AHORA?
    revert(estado_dir=None) -> str                        idempotente (sirve de higiene)
    verificar_retirada(estado_dir=None) -> {ok, evidencia}
    Opcionales (04-12-2026):
    PERSISTENCIA = "hasta_retirada" | "transitoria"       por defecto hasta_retirada
    duracion_s(params) -> float                           obligatoria si es transitoria
    preparar(params) -> dict                              condición previa, ANTES de la guardia;
                                                          la deshace revert()
    HUECO_METRICAS_TOLERADO_S = {cluster: s}              (07-12-2026) hueco de métricas que la
                                                          avería provoca en su cluster
    SCRAPES_CORTADOS = {cluster: "todos" | (jobs…)}       (10-12-2026, 50–52) scrapes que la avería
                                                          corta a propósito: no cuentan tras inyectar
    MARGEN_TRANSITORIA_S = s                              (10-12-2026, 51) margen propio de una
                                                          transitoria de duración no controlable
    replicas_preparadas(params) -> {deployment: n}        (15-12-2026, 56) réplicas con las que
                                                          preparar() deja la aplicación: las exige
                                                          el portón de ANTES; el de después, no

CONTRATO DE LA SALUD
    porton(escenario, log[, replicas]) -> (ok, evidencia)  4 clusters arriba + nodo sano (CPU,
                                                           swap, QoS) + aplicación en su sitio;
                                                           `replicas` = replicas_preparadas() de la
                                                           avería (solo antes y si la declara)
    esperar_linea_base(escenario, log) -> (ok, evidencia)  sano de forma sostenida (3 min)
    clusters_arriba(desde_s, log[, tolerados][, cortados]) -> (ok, ev)
                                                           ningún cluster caído en los últimos
                                                           desde_s segundos (durante el run);
                                                           `tolerados` = HUECO_METRICAS_TOLERADO_S
                                                           y `cortados` = SCRAPES_CORTADOS de la
                                                           avería (solo si los declara)
"""
from __future__ import annotations

import importlib
import importlib.util
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
DIR_ESCENARIOS = RAIZ / "scenarios"

# Herramientas que conoce el motor: nombre -> (módulo, clase)
HERRAMIENTAS = {
    "claude_code": ("herramientas.claude_code", "ClaudeCode"),
    "codex": ("herramientas.codex", "Codex"),
    "reglas_p1": ("herramientas.evaluar_reglas", "ReglasP1"),
}

ATRIBUTOS_ESCENARIO = ("AVERIA_ID", "NOMBRE", "CLUSTER", "T_MAX_SEGURIDAD_S",
                       "inject", "verificar_activa", "revert", "verificar_retirada")
PERSISTENCIAS = ("hasta_retirada", "transitoria")


class PiezaPendiente(RuntimeError):
    """Una pieza del motor todavía no está implementada."""


def _asegurar_raiz_en_path() -> None:
    if str(RAIZ) not in sys.path:
        sys.path.insert(0, str(RAIZ))


def cargar_escenario(nombre: str):
    """'s2' o '2' -> (clave 's2', módulo scenarios/s2_*.py)."""
    clave = nombre if nombre.startswith("s") else f"s{nombre}"
    candidatos = sorted(DIR_ESCENARIOS.glob(f"{clave}_*.py"))
    if len(candidatos) != 1:
        raise SystemExit(f"se esperaba exactamente un scenarios/{clave}_*.py y hay "
                         f"{len(candidatos)}: {[c.name for c in candidatos]}")
    spec = importlib.util.spec_from_file_location(f"escenario_{clave}", candidatos[0])
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    faltan = [a for a in ATRIBUTOS_ESCENARIO if not hasattr(modulo, a)]
    persistencia = getattr(modulo, "PERSISTENCIA", "hasta_retirada")
    if persistencia not in PERSISTENCIAS:
        faltan.append(f"PERSISTENCIA válida ({persistencia!r} no es {PERSISTENCIAS})")
    if persistencia == "transitoria" and not hasattr(modulo, "duracion_s"):
        faltan.append("duracion_s (obligatoria en una avería transitoria)")
    if faltan:
        raise SystemExit(f"{candidatos[0].name} no cumple la interfaz del motor: falta {faltan}")
    return clave, modulo


def _importar(modulo: str, clase: str, paso: int, que: str):
    _asegurar_raiz_en_path()
    try:
        return getattr(importlib.import_module(modulo), clase)
    except ModuleNotFoundError as e:
        # Solo es «pendiente» si lo que falta es el propio módulo de la pieza; si falta algo que
        # la pieza importa, es un error de verdad y se deja ver tal cual.
        if e.name and (e.name == modulo or modulo.startswith(e.name + ".")):
            raise PiezaPendiente(f"falta {que} ({modulo.replace('.', '/')}.py, paso {paso})") from e
        raise


def cargar_herramientas(nombres: list[str]) -> list:
    herramientas = []
    for n in nombres:
        if n not in HERRAMIENTAS:
            raise SystemExit(f"herramienta desconocida: {n} (conocidas: {sorted(HERRAMIENTAS)})")
        modulo, clase = HERRAMIENTAS[n]
        herramientas.append(_importar(modulo, clase, 2, f"el adaptador de {n}")())
    return herramientas


def cargar_grabador():
    return _importar("motor.grabador_xk", "GrabadorXk", 3, "el grabador de X_k")()


def cargar_salud():
    return _importar("motor.salud", "Salud", 4, "la comprobación de salud")()


def cargar_borrado_eventos():
    """borrar_eventos(log) -> dict: borra los eventos de la aplicación antes de cada guardia."""
    return _importar("motor.eventos", "borrar_eventos", 4, "el borrado de eventos")
