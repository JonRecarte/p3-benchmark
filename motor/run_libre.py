"""Un run del modo libre (CLAUDE.md §6.3). Nadie ejecuta acciones: las herramientas solo proponen.

    0  higiene: revert() por si quedó algo de un run anterior · CONDICIÓN PREVIA de la avería, si
       la tiene (`preparar()`, p. ej. s4 llena fog) · empieza la GUARDIA
    1  portón de salud (los 4 clusters arriba), línea base sana sostenida y ningún cluster caído
       entretanto   (si no: ABORTADO, no se crea el run y se deshace la condición previa)
    2  se crea run_<n>, empieza la grabación de X_k y cada herramienta ABRE SU SESIÓN del run
    3  instante «base»: las herramientas trabajan sobre el sistema sano
    4  se inyecta la avería
    5  instantes +30 s, +2 min y +5 min: ¿algún cluster caído? ¿está la avería en el estado que
       dice su contrato? → las herramientas trabajan. Tras la última pregunta: ¿algún cluster caído?
    6  se cierran las sesiones y se retira la avería SIEMPRE, pase lo que pase, y se verifica
    7  salud después, fin de la grabación de X_k, run.json, averia.json y resumen.csv

CONTRATO DE PERSISTENCIA (decidido el 04-12-2026). Cada avería declara `PERSISTENCIA`:
  · «hasta_retirada» (por defecto): tiene que estar activa en todos los instantes.
  · «transitoria» (s3): declara `duracion_s(params)`; tiene que estar activa antes de ese tiempo
    y RETIRADA POR SÍ SOLA después. A ±`margen_transitoria_s` del fin no se juzga, ni durante
    lo que tardó inject() (la avería arranca dentro de esa llamada y los instantes se cuentan
    desde que vuelve).
  Si en algún instante no está en el estado de su contrato, el run queda INVALIDO.

CONDICIÓN PREVIA (decidido el 04-12-2026). Una avería puede declarar `preparar(params)`: el motor
la llama tras la higiene y ANTES del inicio de la guardia, así que lo que prepara es «contexto»
anterior a la guardia y la pregunta «base» ya lo ve. Si el run se aborta antes de inyectar, se
deshace con `revert()` (y se verifica con `verificar_retirada()`).

RUNS INDEPENDIENTES (decidido el 04-12-2026). En las campañas del 04-12-2026 Claude encontró en el
historial de Prometheus las inyecciones de los runs anteriores y las usó como evidencia («ráfagas
recurrentes», «como pasó a las 14:15»). Por eso cada run tiene un INICIO DE GUARDIA (justo antes
del portón: la avería del run anterior ya se retiró y el testbed se recuperó) que va en cada
pregunta, y el prompt prohíbe mirar antes de esa hora. Es una instrucción, no un candado: se
audita en el análisis con los comandos de cada respuesta.

UN CLUSTER CAÍDO A MITAD DE RUN LO ANULA (decidido el 04-12-2026): antes de cada pregunta y tras
la última se comprueba que ningún cluster ha caído desde la comprobación anterior (salud.py). Si
cae, no se hacen más preguntas, se retira la avería como siempre y el run queda INVALIDO.

UNA SESIÓN POR RUN (decidido el 02-12-2026): cada herramienta mantiene una sola conversación
desde la línea base hasta +5 min y recibe la misma pregunta en cada instante (solo cambia la
hora); el run siguiente abre otra sesión. Todas las herramientas trabajan a la vez en el mismo
instante. Si un instante empieza tarde (porque el anterior aún no había terminado), se anota
el retraso; no se salta.
"""
from __future__ import annotations

import json
import sys
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeout
from dataclasses import dataclass, field
from datetime import timedelta
from pathlib import Path

from motor import almacen
from motor.almacen import ahora, iso

RAIZ = almacen.RAIZ
if str(RAIZ / "validation") not in sys.path:
    sys.path.insert(0, str(RAIZ / "validation"))
import json_schema_subset  # noqa: E402

ESQUEMA_RESPUESTA = RAIZ / "contracts" / "free-response.schema.json"

# Instantes tras la inyección (CLAUDE.md §6.3). El instante «base» va antes de inyectar.
# Son «no antes de»: cada pregunta sale a su hora prevista o al acabar la anterior, lo que ocurra
# más tarde. La hora real queda en run.json y meta.json (hora_real, retraso_s).
INSTANTES = (("t030", 30), ("t120", 120), ("t300", 300))
# Red de seguridad, no un límite de trabajo (04-12-2026): no se pierden respuestas por tiempo; solo
# corta a una herramienta colgada. Antes eran 90 s (180 s la base): en los pilotos se perdieron
# respuestas que necesitaban ~100–110 s; la más larga completada tardó 78 s.
LIMITE_S = 300
MARGEN_ADAPTADOR_S = 60      # si el adaptador no vuelve en su límite + esto, se da por ERROR
MARGEN_TRANSITORIA_S = 5     # avería transitoria: a ±esto de su fin no se juzga si está activa

ESTADOS_ADAPTADOR = ("COMPLETADA", "TIMEOUT", "ERROR")     # sin límite de comandos (02-12-2026)


FORMATO_HORA_PREGUNTA = "%Y-%m-%d %H:%M:%S"     # el de {hora_utc} y {inicio_guardia_utc}


class ClusterCaido(Exception):
    """Un cluster cayó durante el run: no se hacen más preguntas (ya anotado en run.json)."""


class RetiradaInsegura(RuntimeError):
    """No se puede garantizar que la avería se retiró. La campaña se para en seco: el run
    siguiente se mediría sobre la avería anterior. Guarda las dos causas, si las hay."""

    def __init__(self, motivo: str, causa_cuerpo: BaseException | None = None,
                 causa_revert: BaseException | None = None):
        self.motivo = motivo
        self.causa_cuerpo = causa_cuerpo
        self.causa_revert = causa_revert
        partes = [motivo]
        if causa_cuerpo is not None:
            partes.append(f"causa en el run: {causa_cuerpo!r}")
        if causa_revert is not None:
            partes.append(f"causa en el revert: {causa_revert!r}")
        super().__init__(" · ".join(partes))


@dataclass
class Opciones:
    sin_averia: bool = False
    params: dict | None = None
    instantes: tuple = INSTANTES
    limite_s: float = LIMITE_S
    margen_s: float = MARGEN_ADAPTADOR_S
    margen_transitoria_s: float = MARGEN_TRANSITORIA_S
    borrar_eventos: object = None      # borrar_eventos(log) -> dict, justo antes de la guardia
    lanzamiento: dict = field(default_factory=dict)


@dataclass
class Resultado:
    estado: str                    # COMPLETADO | ABORTADO | INVALIDO
    motivo: str | None = None
    run_dir: Path | None = None


# ---------------------------------------------------------------------------- un instante

def _invocar_todas(herramientas, instante: str, hora_real, inicio_guardia, run_dir: Path,
                   op: Opciones, limite_s: float) -> dict:
    """Lanza todas las herramientas a la vez y espera a que vuelvan (o venza el margen)."""
    hora_utc = hora_real.strftime(FORMATO_HORA_PREGUNTA)
    inicio_guardia_utc = inicio_guardia.strftime(FORMATO_HORA_PREGUNTA)
    cancelar = threading.Event()
    ex = ThreadPoolExecutor(max_workers=max(1, len(herramientas)), thread_name_prefix="herramienta")
    futuros = {}
    resultados = {}
    try:
        for h in herramientas:
            d = run_dir / h.nombre / instante
            d.mkdir(parents=True, exist_ok=False)
            futuros[h.nombre] = ex.submit(h.invocar, instante=instante, hora_utc=hora_utc,
                                          inicio_guardia_utc=inicio_guardia_utc,
                                          dir_instante=d, limite_s=limite_s, cancelar=cancelar)
        limite = time.monotonic() + limite_s + op.margen_s
        for nombre, f in futuros.items():
            try:
                resultados[nombre] = f.result(timeout=max(0.0, limite - time.monotonic()))
            except FuturesTimeout:
                resultados[nombre] = {"estado": "ERROR", "error":
                                      f"el adaptador no devolvió en {limite_s + op.margen_s} s"}
            except Exception as e:
                resultados[nombre] = {"estado": "ERROR", "error": f"el adaptador falló: {e!r}"}
    finally:
        cancelar.set()          # a quien siga trabajando (o si nos interrumpen): que pare
        ex.shutdown(wait=False, cancel_futures=True)
    return resultados


def _guardar_invocacion(d: Path, herramienta: str, contexto: dict, res: dict | None,
                        esquema: dict) -> tuple[dict, object]:
    """Valida la respuesta con el esquema y escribe respuesta.json y meta.json (una sola vez)."""
    res = dict(res or {})
    respuesta = res.pop("respuesta", None)
    estado_adaptador = res.pop("estado", None) or "ERROR"
    estado = estado_adaptador if estado_adaptador in ESTADOS_ADAPTADOR else "ERROR"
    validacion = None
    if respuesta is None:
        if estado == "COMPLETADA":
            estado = "FORMATO_INVALIDO"
            validacion = {"ok": False, "errores": ["la herramienta no entregó respuesta"]}
    else:
        try:
            errores = json_schema_subset.validate(respuesta, esquema)
        except Exception as e:
            errores = [{"message": f"el validador falló: {e!r}"}]
        validacion = {"ok": not errores, "errores": errores[:50]}
        if errores and estado == "COMPLETADA":
            estado = "FORMATO_INVALIDO"
    almacen.escribir_json(d / "respuesta.json", respuesta)
    meta = {"herramienta": herramienta, **contexto, "estado": estado,
            "estado_adaptador": estado_adaptador, "validacion": validacion, **res}
    meta["sha256"] = almacen.huellas(d)
    almacen.escribir_json(d / "meta.json", meta)
    return meta, respuesta


def _dict(x) -> dict:
    return x if isinstance(x, dict) else {}


def _len(x):
    return len(x) if isinstance(x, list) else None


def _fila(run: dict, herramienta: str, contexto: dict, meta: dict, respuesta) -> dict:
    r = _dict(respuesta)
    comp = _dict(r.get("componente_afectado"))
    acc = _dict(r.get("accion_propuesta"))
    tokens = _dict(meta.get("tokens"))
    cuota = _dict(meta.get("cuota"))
    return {
        "lanzamiento": run["lanzamiento"].get("id"), "run": run["run"],
        "escenario": run["escenario"], "averia_id": run["averia_id"],
        "sin_averia": run["sin_averia"], "estado_run": run.get("estado"),
        "herramienta": herramienta,
        **{k: contexto.get(k) for k in ("instante", "offset_s", "hora_prevista", "hora_real",
                                        "retraso_s", "averia_activa", "xk_ref")},
        "estado": meta.get("estado"), "validacion_ok": _dict(meta.get("validacion")).get("ok"),
        "hay_problema": r.get("hay_problema"), "gravedad": r.get("gravedad"),
        "confianza": r.get("confianza"),
        "cluster": comp.get("cluster"), "namespace": comp.get("namespace"),
        "tipo": comp.get("tipo"), "nombre": comp.get("nombre"),
        "n_comandos_propuestos": _len(acc.get("comandos")), "n_pasos": _len(acc.get("secuencia")),
        "n_comandos": meta.get("n_comandos"), "n_denegados": meta.get("n_denegados"),
        "duracion_s": meta.get("duracion_s"),
        "tokens_entrada": tokens.get("entrada"), "tokens_salida": tokens.get("salida"),
        "tokens_cache_creacion": tokens.get("cache_creacion"),
        "tokens_cache_lectura": tokens.get("cache_lectura"),
        "coste_equiv_usd": meta.get("coste_equiv_usd"),
        "uso_5h": cuota.get("uso_5h"), "uso_7d": cuota.get("uso_7d"),
        "version_herramienta": meta.get("version_herramienta"), "modelo": meta.get("modelo"),
    }


# ---------------------------------------------------------------------------- el run

def _ficha_averia(escenario, clave: str, op: Opciones) -> dict:
    if op.sin_averia:
        return {"sin_averia": True, "escenario_referencia_salud": clave}
    return {
        "sin_averia": False, "escenario": clave,
        **{k.lower(): getattr(escenario, k, None) for k in (
            "AVERIA_ID", "NOMBRE", "GRUPO", "PILAR", "ACCION_HIPOTESIS", "PERSISTENCIA",
            "CLUSTER", "NAMESPACE", "WORKLOAD", "T_MAX_SEGURIDAD_S", "PARAMS_POR_DEFECTO",
            "SCRAPES_CORTADOS", "MARGEN_TRANSITORIA_S")},
        "params_pedidos": op.params,
        "verificaciones": [],
    }


def persistencia(escenario) -> str:
    return getattr(escenario, "PERSISTENCIA", None) or "hasta_retirada"


def estado_esperado(escenario, op: Opciones, transcurrido_s: float, duracion: float | None,
                    duracion_inject_s: float = 0.0):
    """True = tiene que estar activa · False = tiene que haberse retirado sola · None = no se
    juzga (a ±margen del fin de una transitoria).

    `transcurrido_s` se cuenta desde que inject() VOLVIÓ (t0, la referencia de los instantes),
    pero la avería arrancó en algún momento DENTRO de inject(), que dura `duracion_inject_s`
    (~7 s medidos en s3 el 04-12-2026). Así que su fin cae entre D − duracion_inject_s y D:
    solo se exige «activa» antes de lo primero y «retirada» después de lo segundo.

    MARGEN PROPIO (10-12-2026, avería 51): una transitoria cuya duración no controlamos (el
    reinicio de fog dura lo que tarde en volver) declara `MARGEN_TRANSITORIA_S`; cuenta el mayor
    de los dos márgenes."""
    if persistencia(escenario) != "transitoria":
        return True
    margen = max(float(op.margen_transitoria_s),
                 float(getattr(escenario, "MARGEN_TRANSITORIA_S", 0) or 0))
    if transcurrido_s + duracion_inject_s < duracion - margen:
        return True
    if transcurrido_s > duracion + margen:
        return False
    return None


def ejecutar_run(escenario, clave: str, herramientas: list, grabador, salud, dir_esc: Path,
                 diario: almacen.Diario, op: Opciones) -> Resultado:
    log = diario.log
    real = not op.sin_averia

    # 0 · higiene
    if real:
        try:
            log(f"0/7 higiene: {escenario.revert()}")
        except Exception as e:
            raise RetiradaInsegura("el revert() de higiene inicial falló: no se puede garantizar "
                                   "que el entorno esté limpio antes de empezar", None, e)

    # 0 · condición previa de la avería (antes de la guardia: es contexto, no la avería)
    preparacion = None
    previas = None           # réplicas con las que la condición previa deja la aplicación
    eventos = None
    preparada = False

    def deshacer_preparacion() -> None:
        """Run abortado antes de inyectar: se deshace la condición previa y se verifica (una sola
        vez). Si no se puede garantizar, RetiradaInsegura: la campaña se para."""
        nonlocal preparada
        if not preparada:
            return
        preparada = False
        try:
            log(f"   se deshace la condición previa: {escenario.revert()}")
            r = _dict(escenario.verificar_retirada())
        except Exception as e:
            raise RetiradaInsegura("no se pudo deshacer la condición previa", None, e)
        if not r.get("ok"):
            raise RetiradaInsegura(f"la condición previa no se deshizo: {r}")
        log("   condición previa deshecha y verificada")

    def abortar(motivo_log: str, motivo: str) -> Resultado:
        log(f"   ABORTADO: {motivo_log}")
        deshacer_preparacion()
        return Resultado("ABORTADO", motivo)

    try:
        if real and hasattr(escenario, "preparar"):
            log("0/7 condición previa de la avería (antes de la guardia)")
            preparada = True                 # aunque falle a medias, hay que deshacerla
            try:
                preparacion = escenario.preparar(op.params)
            except Exception as e:
                return abortar(f"la condición previa no se pudo preparar: {e!r}",
                               f"condición previa: {e!r}")
            log("   condición previa lista")
            if hasattr(escenario, "replicas_preparadas"):
                previas = escenario.replicas_preparadas(op.params)

        # Lo último antes de la guardia: borrar los eventos del run anterior (motor/eventos.py).
        if op.borrar_eventos is not None:
            eventos = op.borrar_eventos(log)

        # La guardia empieza aquí: las herramientas no pueden mirar nada anterior (va en cada
        # pregunta)
        inicio_guardia = ahora()
        log(f"   inicio de la guardia: {inicio_guardia.strftime(FORMATO_HORA_PREGUNTA)} UTC "
            "(las herramientas no pueden mirar antes)")

        # 1 · salud antes
        log("1/7 portón de salud")
        ok, ev_porton = (salud.porton(escenario, log, replicas=previas) if previas
                         else salud.porton(escenario, log))
        if not ok:
            return abortar("el portón de salud no pasa · no se crea el run ni se inyecta nada",
                           "portón de salud")
        t_clusters = time.monotonic()           # desde aquí se vigila que ningún cluster caiga
        log("   esperando a que el testbed esté sano de forma sostenida")
        ok, ev_linea = salud.esperar_linea_base(escenario, log)
        if not ok:
            return abortar("el testbed no está sano de forma sostenida · no se crea el run",
                           "línea base no sana")
        t = time.monotonic()
        ok, ev_clusters = salud.clusters_arriba(t - t_clusters, log)
        t_clusters = t
        if not ok:
            return abortar("un cluster cayó durante la línea base · no se crea el run",
                           "cluster caído durante la línea base")
    except RetiradaInsegura:
        raise
    except BaseException:                       # Ctrl-C, SIGTERM o error: se deshace y se propaga
        deshacer_preparacion()
        raise

    # 2 · el run existe a partir de aquí
    run_dir = almacen.nuevo_run(dir_esc)
    run_id = f"{dir_esc.name}_{run_dir.name}"
    dir_averia = run_dir / "averia"
    dir_averia.mkdir()
    esquema = json.loads(ESQUEMA_RESPUESTA.read_text(encoding="utf-8"))
    run = {
        "run": run_dir.name, "run_id": run_id, "escenario": clave,
        "averia_id": None if op.sin_averia else escenario.AVERIA_ID,
        "sin_averia": op.sin_averia, "lanzamiento": op.lanzamiento,
        "herramientas": [h.nombre for h in herramientas],
        "limite_s": op.limite_s,
        "instantes_previstos": [["base", None]] + [list(x) for x in op.instantes],
        "esquema_respuesta_sha256": almacen.sha256(ESQUEMA_RESPUESTA),
        "inicio_guardia": iso(inicio_guardia),
        "eventos_borrados": eventos,
        "t_inicio": iso(ahora()),
        "salud_antes": {"porton": ev_porton, "linea_base": ev_linea, "clusters": ev_clusters},
        "clusters": [],
        "instantes": [],
    }
    averia = _ficha_averia(escenario, clave, op)
    if preparacion is not None:
        averia["preparacion"] = preparacion
    duracion = None
    if real and persistencia(escenario) == "transitoria":
        duracion = float(escenario.duracion_s(op.params))
        averia["duracion_s"] = duracion
    invocaciones = []        # (herramienta, contexto, meta, respuesta) → filas de resumen.csv
    log(f"2/7 {run_dir.name} creado ({run_dir})")

    grabando = False
    excepcion_cuerpo = None
    inyectada = False        # desde aquí cuentan SCRAPES_CORTADOS y el hueco tolerado

    def instante(nombre: str, offset, hora_prevista, activa: bool, esperada=None) -> None:
        hora_real = ahora()
        xk = grabador.ultimo() if grabando else None
        retraso = round((hora_real - hora_prevista).total_seconds(), 1) if hora_prevista else None
        limite_s = op.limite_s
        contexto = {"instante": nombre, "offset_s": offset, "hora_prevista": iso(hora_prevista),
                    "hora_real": iso(hora_real), "retraso_s": retraso, "averia_activa": activa,
                    "averia_esperada": esperada,
                    "xk_ref": f"xk/{xk}" if xk else None, "limite_s": limite_s,
                    "inicio_guardia": iso(inicio_guardia)}
        run["instantes"].append(contexto)
        resultados = _invocar_todas(herramientas, nombre, hora_real, inicio_guardia, run_dir, op,
                                    limite_s)
        for h in herramientas:
            meta, respuesta = _guardar_invocacion(run_dir / h.nombre / nombre, h.nombre, contexto,
                                                  resultados.get(h.nombre), esquema)
            invocaciones.append((h.nombre, contexto, meta, respuesta))
            hp = _dict(respuesta).get("hay_problema")
            log(f"      {h.nombre}: {meta['estado']} · {meta.get('duracion_s')} s · "
                f"hay_problema={hp}")

    def comprobar_clusters(antes_de: str) -> None:
        """¿Ha caído algún cluster desde la comprobación anterior? Si sí: ClusterCaido."""
        nonlocal t_clusters
        t = time.monotonic()
        # Tras la inyección, el hueco de métricas que la propia avería provoca en su cluster no
        # cuenta como caída (HUECO_METRICAS_TOLERADO_S, decidido el 07-12-2026; ver salud.py).
        # La comprobación de la línea base, antes de inyectar, no lo usa. Tampoco cuentan los
        # scrapes que la avería corta a propósito (SCRAPES_CORTADOS, 10-12-2026, averías 50–52).
        kw = {}
        if inyectada:
            tolerados = getattr(escenario, "HUECO_METRICAS_TOLERADO_S", None) or {}
            cortados = getattr(escenario, "SCRAPES_CORTADOS", None) or {}
            if tolerados:
                kw["tolerados"] = tolerados
            if cortados:
                kw["cortados"] = cortados
        ok_c, ev_c = salud.clusters_arriba(t - t_clusters, log, **kw)
        t_clusters = t
        run["clusters"].append({"antes_de": antes_de, "t": iso(ahora()), **ev_c})
        if not ok_c:
            run["cluster_caido"] = {"antes_de": antes_de, "problemas": ev_c.get("problemas")}
            log(f"   INVALIDO: cluster caído (comprobación «{antes_de}») · no se hacen más "
                "preguntas")
            raise ClusterCaido(antes_de)

    preparadas = []          # herramientas con la sesión abierta: hay que cerrarlas
    try:
        grabador.iniciar(run_dir / "xk")
        grabando = True
        for h in herramientas:
            h.preparar(run_dir / h.nombre)          # abre la sesión del run
            preparadas.append(h)

        log("3/7 instante base (sin avería)")
        instante("base", None, None, False)

        if real:
            if getattr(escenario, "SCRAPES_CORTADOS", None):
                # Desde la inyección esos scrapes ya no se miran: lo anterior (la pregunta base)
                # se comprueba entero aquí (10-12-2026, averías 50–52; ver salud.py).
                comprobar_clusters("inyección")
            log(f"4/7 inyectando {clave} · parámetros {op.params or 'por defecto'}")
            inyectada = True                 # la avería puede empezar dentro de inject()
            t_llamada = time.monotonic()
            averia["inyeccion"] = escenario.inject(run_id, op.params, estado_dir=dir_averia)
            averia["duracion_inject_s"] = round(time.monotonic() - t_llamada, 2)
        else:
            log("4/7 SIN AVERÍA: no se inyecta nada (los instantes se cuentan desde aquí)")
        t0 = time.monotonic()
        t0_reloj = ahora()
        run["t_referencia"] = iso(t0_reloj)          # = hora de la inyección en un run real

        for nombre, offset in op.instantes:
            espera = t0 + offset - time.monotonic()
            if espera > 0:
                time.sleep(espera)
            if real and time.monotonic() - t0 > escenario.T_MAX_SEGURIDAD_S:
                log(f"   CORTE DE SEGURIDAD: se supera T_MAX_SEGURIDAD_S "
                    f"({escenario.T_MAX_SEGURIDAD_S} s); no se hacen más instantes")
                run["corte_seguridad"] = True
                break
            comprobar_clusters(nombre)
            activa = False
            esperada = None
            if real:
                transcurrido = time.monotonic() - t0
                esperada = estado_esperado(escenario, op, transcurrido, duracion,
                                           averia["duracion_inject_s"])
                v = escenario.verificar_activa(estado_dir=dir_averia)
                activa = bool(_dict(v).get("ok"))
                averia["verificaciones"].append({"instante": nombre, "t": iso(ahora()),
                                                 "transcurrido_s": round(transcurrido, 1),
                                                 "esperada": esperada, **_dict(v)})
                if esperada is not None and activa != esperada:
                    log(f"   AVISO: la avería NO está en el estado de su contrato en {nombre} "
                        f"(activa={activa}, debía estar {'activa' if esperada else 'retirada'})")
                elif esperada is False:
                    log(f"   la avería transitoria ya terminó sola (duraba {duracion:g} s), "
                        "como prevé su contrato")
            log(f"5/7 instante {nombre} (+{offset} s)")
            instante(nombre, offset, t0_reloj + timedelta(seconds=offset), activa, esperada)
        else:
            comprobar_clusters("cierre")            # cubre la última pregunta
    except ClusterCaido:
        pass                            # ya anotado en run["cluster_caido"]; se cierra y retira
    except BaseException as e:          # incluye Ctrl-C y SIGTERM: primero se retira la avería
        excepcion_cuerpo = e
        if isinstance(e, KeyboardInterrupt):
            log("   INTERRUMPIDO: se retira la avería antes de salir")
        else:
            log(f"   ERROR en el run: {e!r}")
            for linea in traceback.format_exc().splitlines():
                log(f"      {linea}")

    # 6 · se cierran las sesiones de las herramientas y se retira la avería (siempre)
    if preparadas:
        log("6/7 cerrando la sesión de " + ", ".join(h.nombre for h in preparadas))
    for h in preparadas:
        try:
            run.setdefault("sesiones", {})[h.nombre] = (
                h.cerrar() if hasattr(h, "cerrar") else None)
        except BaseException as e:      # cerrar nunca debe impedir la retirada
            run.setdefault("sesiones", {})[h.nombre] = {"error": repr(e)}
    excepcion_revert = None
    retirada = None
    if real:
        log("6/7 retirando la avería")
        try:
            averia["revert"] = {"t": iso(ahora()), "mensaje": escenario.revert(estado_dir=dir_averia)}
        except BaseException as e:
            excepcion_revert = e
            averia["revert"] = {"t": iso(ahora()), "error": repr(e)}
        try:
            retirada = _dict(escenario.verificar_retirada(estado_dir=dir_averia))
        except BaseException as e:
            retirada = {"ok": False, "error": repr(e)}
        averia["retirada"] = {"t": iso(ahora()), **retirada}
        log(f"   retirada {'verificada' if retirada.get('ok') else 'NO VERIFICADA'}")

    # 7 · salud después y cierre
    if not isinstance(excepcion_cuerpo, KeyboardInterrupt):
        log("7/7 salud después")
        try:
            ok_d, ev_d = salud.porton(escenario, log)
            run["salud_despues"] = {"ok": ok_d, "porton": ev_d}
        except BaseException as e:
            run["salud_despues"] = {"ok": None, "error": repr(e)}
    if grabando:
        try:
            run["xk"] = grabador.parar()
        except BaseException as e:
            run["xk"] = {"error": repr(e)}

    retirada_ok = (not real) or (excepcion_revert is None and bool(retirada and retirada.get("ok")))
    fuera_de_contrato = [v["instante"] for v in averia.get("verificaciones", [])
                         if v.get("esperada") is not None and bool(v.get("ok")) != v["esperada"]]
    hechos = [c["instante"] for c in run["instantes"]]
    if not retirada_ok:
        estado, motivo = "RETIRADA_INSEGURA", "no se pudo verificar que la avería se retiró"
    elif isinstance(excepcion_cuerpo, KeyboardInterrupt):
        estado, motivo = "INTERRUMPIDO", "Ctrl-C o SIGTERM"
    elif excepcion_cuerpo is not None:
        estado, motivo = "INVALIDO", f"excepción en el run: {excepcion_cuerpo!r}"
    elif run.get("cluster_caido"):
        cc = run["cluster_caido"]
        estado, motivo = "INVALIDO", (f"cluster caído durante el run (comprobación "
                                      f"«{cc['antes_de']}»): {'; '.join(cc['problemas'] or [])}")
    elif run.get("corte_seguridad"):
        estado, motivo = "INVALIDO", "corte de seguridad antes del último instante"
    elif fuera_de_contrato:
        estado, motivo = "INVALIDO", (f"la avería no estaba en el estado de su contrato "
                                      f"({persistencia(escenario)}) en {fuera_de_contrato}")
    elif len(hechos) != len(op.instantes) + 1:
        estado, motivo = "INVALIDO", f"instantes hechos: {hechos}"
    else:
        estado, motivo = "COMPLETADO", None
    run.update({"estado": estado, "motivo": motivo, "t_fin": iso(ahora()),
                "retirada_ok": retirada_ok if real else None})

    try:
        almacen.escribir_json(dir_averia / "averia.json", averia)
        almacen.escribir_json(run_dir / "run.json", run)
        almacen.anadir_resumen(dir_esc / "resumen.csv",
                               [_fila(run, *inv) for inv in invocaciones])
    except Exception as e:
        log(f"   ERROR al guardar el cierre del run: {e!r}")
    log(f"   {run_dir.name}: {estado}" + (f" · {motivo}" if motivo else ""))

    if not retirada_ok:
        raise RetiradaInsegura(motivo, excepcion_cuerpo, excepcion_revert)
    if isinstance(excepcion_cuerpo, KeyboardInterrupt):
        raise excepcion_cuerpo
    return Resultado("COMPLETADO" if estado == "COMPLETADO" else "INVALIDO", motivo, run_dir)
