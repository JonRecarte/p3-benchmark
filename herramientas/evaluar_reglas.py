#!/usr/bin/env python3
"""Reglas de P1 como herramienta evaluada (la nº 1 de CLAUDE.md §6.2). Deciden, pero NO actúan.

QUÉ HACE
  Pasa cada X_k grabado (uno cada 10 s) por las reglas del orquestador de P1 y guarda lo que
  habría decidido. En los cuatro instantes del run (base, +30 s, +2 min, +5 min) escribe su
  respuesta con el mismo esquema que Claude Code y Codex. No usa IA ni consulta el testbed: solo
  lee los X_k del run, que llevan el mismo catálogo de métricas que usa el orquestador.

DOS VERSIONES (aprobadas el 15-12-2026), calculadas a la vez
  · adaptada   → respuesta.json. Es la principal. Las mismas reglas con lo que el prompt ya dice a
                 las IAs: latencia máxima de 300 ms (no 100), Kepler no es fiable (no se usa) y el
                 client es el de edge (el catálogo de P1 lo confunde con el segundo, de cloud).
  · tal_cual   → respuesta_tal_cual.json. Las reglas de P1 sin tocar.

POR QUÉ NO PUEDE ACTUAR
  · actuation_enabled siempre false (modo sombra del propio orquestador);
  · los módulos congelados no tienen acceso a `subprocess`, `requests` ni `socket` (_Prohibido).

LÍMITES (se declaran en cada respuesta cuando aplican)
  · Como nada se ejecuta, la escalera no pasa del primer peldaño (RESTART): los siguientes exigen
    un reinicio EJECUTADO hace poco. La escalera completa se verá en el modo controlado.
  · E01 (conectividad) necesita una sonda directa al pod y resolver el nombre desde un pod. No
    están en X_k: cuando solo falta eso para decidir, la respuesta dice que no es evaluable.
  · En X_k, los ratios de CPU y memoria del client mezclan los dos clients y no se pueden separar.
  · `confianza` es 1.0 fija: las reglas no la estiman. No es comparable con la de las IAs.

USO
  Sobre runs ya grabados (crea reglas_p1/ dentro de cada run; no toca ningún fichero existente):
    python3 herramientas/evaluar_reglas.py --todos
    python3 herramientas/evaluar_reglas.py s2 s3/run_004
    python3 herramientas/evaluar_reglas.py s2 --en /ruta/de/prueba     # no escribe en campaigns/
  Como herramienta del motor: la clase ReglasP1 cumple el contrato de motor/piezas.py.
"""
from __future__ import annotations

import argparse
import copy
import csv
import importlib
import json
import os
import re
import shutil
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
for _p in (RAIZ / "validation", RAIZ):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))
import json_schema_subset  # noqa: E402
import yaml  # noqa: E402

from motor import almacen  # noqa: E402
from motor.piezas import PiezaPendiente  # noqa: E402

DIR_REGLAS = RAIZ / "herramientas" / "reglas_p1"
ESQUEMA = RAIZ / "contracts" / "free-response.schema.json"
MODULOS = ("prometheus_data", "actions_executor", "derived_metrics", "guard_hysteresis",
           "controller_core")
FICHEROS = [f"{m}.py" for m in MODULOS] + ["rules.yaml", "actions.yaml", "cost_config.yaml",
                                           "config.k8s.yaml"]
VERSIONES = ("adaptada", "tal_cual")        # la primera es la respuesta principal
LATENCIA_P1_MS, LATENCIA_P3_MS = 100, 300
CLUSTER_CLIENT = "edge"
# Etiqueta de la que sale el valor de las métricas de texto (colector/metrics.yaml, `label:`)
ETIQUETAS_CLIENT = {"client_current_cluster": "cluster", "client_pod_ip": "pod_ip",
                    "client_pod_status": "phase", "client_waiting_reason": "reason"}
NO_OBSERVABLES = ("_direct_reachability", "_dns_resolves")      # no están en X_k

ACTUADORAS = {
    "RESTART_WORKLOAD": "reiniciar", "SET_POD_LIMITS": "subir los límites de",
    "SCALE_REPLICAS": "añadir una réplica a", "MOVE_WORKLOAD": "mover a otro sitio",
    "ROLLBACK_PLACEMENT": "devolver a su sitio anterior", "ISOLATE_WORKLOAD": "aislar",
}
GRAVEDAD_ALERTA = {"critical": "critica", "warning": "media", "info": "baja"}
ORDEN_GRAVEDAD = ("ninguna", "baja", "media", "alta", "critica")


# ---------------------------------------------------------------- módulos congelados de P1

class _Prohibido:
    """Sustituye a subprocess, requests y socket dentro de los módulos de P1."""

    def __init__(self, nombre: str):
        self._nombre = nombre

    def __getattr__(self, atributo):
        raise RuntimeError(f"las reglas evaluadas no pueden usar {self._nombre}.{atributo}")


class _Reloj(datetime):
    """datetime cuyo now() es la hora del X_k que se evalúa, no la del momento de evaluarlo."""
    instante: datetime = datetime(1970, 1, 1, tzinfo=timezone.utc)

    @classmethod
    def now(cls, tz=None):
        if tz is not None:
            return cls.instante.astimezone(tz)
        return cls.instante.astimezone().replace(tzinfo=None)


_p1 = None


def cargar_p1() -> dict:
    """Importa los módulos congelados sin dejar rastro en sys.modules ni en sys.path.

    El colector tiene otro `prometheus_data.py`: sin este cuidado, dentro del motor se mezclarían.
    """
    global _p1
    if _p1 is not None:
        return _p1
    faltan = [f for f in FICHEROS if not (DIR_REGLAS / f).is_file()]
    if faltan:
        raise PiezaPendiente(f"faltan ficheros de las reglas en {DIR_REGLAS}: {faltan}")
    previos = {n: sys.modules.pop(n) for n in MODULOS if n in sys.modules}
    sys.path.insert(0, str(DIR_REGLAS))
    try:
        mods = {n: importlib.import_module(n) for n in MODULOS}
    finally:
        sys.path.remove(str(DIR_REGLAS))
        for n in MODULOS:
            sys.modules.pop(n, None)
        sys.modules.update(previos)

    ejecutor, derivadas, datos = (mods["actions_executor"], mods["derived_metrics"],
                                  mods["prometheus_data"])
    ejecutor.subprocess = _Prohibido("subprocess")
    ejecutor.append_jsonl = lambda ruta, evento: None           # nada se escribe en logs/
    ejecutor.cluster_reachable = lambda *a, **k: True           # sonda en vivo: no se hace
    derivadas.requests = datos.requests = _Prohibido("requests")
    derivadas.socket = _Prohibido("socket")
    derivadas.probe_direct_reachability = lambda *a, **k: None  # no está en X_k
    derivadas.resolve_clusterset_name = lambda *a, **k: None    # no está en X_k
    derivadas.datetime = _Reloj
    hora_local = derivadas._hora_local
    derivadas._hora_local = lambda offset_h, ahora_utc=None: hora_local(
        offset_h, ahora_utc or _Reloj.instante)
    _p1 = mods
    return _p1


def _yaml(nombre: str) -> dict:
    return yaml.safe_load((DIR_REGLAS / nombre).read_text(encoding="utf-8"))


def cargar_config() -> dict:
    """La del orquestador desplegado, siempre en modo sombra y sin log de acciones que leer."""
    config = _yaml("config.k8s.yaml")
    config.setdefault("cost", _yaml("cost_config.yaml") or {})
    config["execution"]["actuation_enabled"] = False
    config["files"] = {"actions_dir": str(DIR_REGLAS / "sin_log" / "actions"),
                       "alerts_dir": str(DIR_REGLAS / "sin_log" / "alerts")}
    return config


# ---------------------------------------------------------------- versión adaptada a P3

def adaptar_reglas(reglas: dict) -> dict:
    """Los umbrales de latencia de 100 ms pasan a 300 ms. Nada más cambia en las reglas."""
    reglas = copy.deepcopy(reglas)

    def recorrer(nodo):
        if isinstance(nodo, dict):
            if nodo.get("metric_ref") == "latency_ms" and nodo.get("value") == LATENCIA_P1_MS:
                nodo["value"] = LATENCIA_P3_MS
            for v in nodo.values():
                recorrer(v)
        elif isinstance(nodo, list):
            for v in nodo:
                recorrer(v)

    recorrer(reglas.get("rules", []))
    return reglas


def adaptar_filas(filas: list[dict]) -> list[dict]:
    """Kepler pasa a valores neutros (ni alarma ni bloquea) y el client es el de edge."""
    salida = []
    for fila in filas:
        f, nombre = dict(fila), fila["metric"]
        if nombre.endswith("_kepler_up"):
            f.update(value=1, status="OK", error=None)
        elif nombre.endswith("_power_watts"):
            f.update(value=0.0, status="OK", error=None)
        elif nombre == "energy_metrics_available":
            f.update(value=0, status="OK", error=None)
        elif nombre in ETIQUETAS_CLIENT and f.get("series"):
            propia = [s for s in f["series"]
                      if (s.get("labels") or {}).get("cluster") == CLUSTER_CLIENT]
            if propia:
                f["value"] = propia[0]["labels"].get(ETIQUETAS_CLIENT[nombre])
            else:
                f.update(value=None, status="NO_DATA")
        salida.append(f)
    return salida


# ---------------------------------------------------------------- un ciclo del orquestador

def _hora(texto: str) -> datetime:
    return datetime.fromisoformat(texto.replace("Z", "+00:00"))


def _num(v):
    return round(v, 3) if isinstance(v, float) else v


class Evaluador:
    """El orquestador de P1 en modo sombra, con una de las dos versiones, durante UN run.

    Cada run empieza sin estado (guardias independientes). La histéresis de A01–A04 avanza con la
    hora de cada X_k.
    """

    def __init__(self, version: str):
        if version not in VERSIONES:
            raise ValueError(f"versión desconocida: {version}")
        self.version = version
        self.p1 = cargar_p1()
        self.config = cargar_config()
        self.acciones = _yaml("actions.yaml").get("actions", {})
        self.reglas = _yaml("rules.yaml")
        if version == "adaptada":
            self.reglas = adaptar_reglas(self.reglas)
        self._e01 = next(r for r in self.reglas["rules"] if r["id"].startswith("E01"))
        self._tmp = tempfile.TemporaryDirectory(prefix="reglas_p1_")
        self._histeresis = self.p1["guard_hysteresis"].HysteresisEngine(
            Path(self._tmp.name) / "histeresis.json")
        self._histeresis.load()

    def cerrar(self) -> None:
        self._histeresis.close()
        self._tmp.cleanup()

    def ciclo(self, xk: dict, nombre_xk: str | None = None) -> dict:
        nucleo, derivadas = self.p1["controller_core"], self.p1["derived_metrics"]
        t = _hora(xk["observed_at"])
        _Reloj.instante = t

        # 1. Métricas: las del X_k más las que deriva el orquestador (igual que run_cycle)
        filas = [dict(o) for o in xk["prometheus"]["observations"]]
        responde = any(f["status"] == "OK" and f.get("collection") in ("promql_scalar",
                                                                       "promql_label")
                       for f in filas)
        for f in filas:
            if f["metric"] == "prometheus_up":
                f.update(value=1 if responde else 0, status="OK_DERIVED", error=None)
        if self.version == "adaptada":
            filas = adaptar_filas(filas)
        crudos = nucleo.rows_to_metric_values(filas)
        extra = [f for f in derivadas.calculate_all_derived(filas, crudos, self.config)
                 if not f["metric"].endswith(NO_OBSERVABLES)]
        valores = nucleo.rows_to_metric_values(filas + extra)

        # 2. Reglas e histéresis de los bloqueos A01–A04
        def ternario(condiciones, workload_id, cluster_id):
            return nucleo.evaluate_conditions_ternary(condiciones, valores, workload_id, cluster_id)

        decision = self.p1["guard_hysteresis"].apply_hysteresis(
            rules_data=self.reglas,
            evaluation=nucleo.evaluate_rules(self.reglas, valores, self.config),
            engine=self._histeresis, ternary_evaluator=ternario, now=t)

        # 3. Ejecutor en sombra: aplica los bloqueos y prepara el comando, sin lanzarlo
        resultados = self.p1["actions_executor"].execute_decisions(
            decision["decisions"], valores, self.config, self.acciones)

        workloads = {w: {"nombre": d["deployment"], "namespace": d["namespace"],
                         "cluster": valores.get(f"{w}_current_cluster")}
                     for w, d in self.config["workloads"].items() if d.get("enabled", True)}
        consultas = {f["metric"]: " ".join(f["query"].split()) for f in filas if f.get("query")}
        estados: dict[str, int] = {}
        for f in filas:
            estados[f["status"]] = estados.get(f["status"], 0) + 1
        return {
            "t": almacen.iso(t), "xk": nombre_xk, "version": self.version,
            "reglas": [self._regla(d, consultas) for d in decision["decisions"]],
            "acciones": [a for r in resultados if (a := self._accion(r, workloads))],
            "alertas": [{"regla": r["rule_id"], "gravedad": r.get("severity")}
                        for r in resultados if r["action_type"] == "ALERT_ONLY"],
            "e01_no_evaluable": [w for w in workloads
                                 if ternario(self._e01["conditions"], w, None)[0] == "UNKNOWN"],
            "errores_reglas": [f"{e['rule_id']}: {e['error']}"
                               for e in decision["evaluated_rules"] if e.get("error")],
            "workloads": workloads,
            "estados_consultas": estados,
        }

    @staticmethod
    def _regla(d: dict, consultas: dict) -> dict:
        return {
            "regla": d["rule_id"], "workload_id": d.get("workload_id"),
            "cluster": d.get("cluster_id"),
            "acciones": [a["type"] for a in d["actions"]],
            "motivos": [a["reason"].strip() for a in d["actions"] if a.get("reason")],
            "histeresis": d.get("hysteresis_state"),
            "provisional": bool(d.get("provisional_block")),
            "evidencias": [{"metrica": e["metric"], "valor": _num(e.get("actual_value")),
                            "operador": e.get("operator"), "umbral": _num(e.get("expected_value")),
                            "consulta": consultas.get(e["metric"])}
                           for e in (d.get("evidence") or []) if e.get("matched")],
        }

    @staticmethod
    def _accion(r: dict, workloads: dict) -> dict | None:
        if r["action_type"] not in ACTUADORAS:
            return None
        if r.get("executed"):                   # imposible en sombra; si pasa, que no se calle
            raise RuntimeError(f"una regla EJECUTÓ una acción en modo sombra: {r}")
        if r.get("blocked"):
            estado = "bloqueada"
        elif r.get("success"):
            estado = "propuesta"
        else:
            estado = "no_aplicable"
        return {"tipo": r["action_type"], "regla": r["rule_id"], "workload_id": r["workload_id"],
                "estado": estado, "motivo": None if estado == "propuesta" else r.get("message"),
                "destino": r.get("to_cluster"),
                "comandos": (r.get("commands") or [r["command"]]) if r.get("command")
                or r.get("commands") else []}


# ---------------------------------------------------------------- respuesta con el esquema común

def _corta(regla: str) -> str:
    return regla.split("_")[0]


def _unicos(xs) -> list:
    return list(dict.fromkeys(xs))


def a_respuesta(c: dict, config: dict) -> dict:
    """Traduce un ciclo al esquema del modo libre. Solo reordena lo que dijeron las reglas."""
    W = c["workloads"]
    propuestas = [a for a in c["acciones"] if a["estado"] == "propuesta"]
    frenadas = [a for a in c["acciones"] if a["estado"] != "propuesta"]
    confirmadas = [r for r in c["reglas"] if not r["provisional"]]
    provisionales = [r for r in c["reglas"] if r["provisional"]]
    hay_problema = bool(c["acciones"] or c["alertas"])

    def nombre(w):
        return f"{W[w]['nombre']} ({W[w]['cluster'] or 'sin sitio conocido'})"

    def frase(acciones):
        partes = []
        for tipo, w in _unicos((a["tipo"], a["workload_id"]) for a in acciones):
            reglas = _unicos(_corta(a["regla"]) for a in acciones
                             if (a["tipo"], a["workload_id"]) == (tipo, w))
            partes.append(f"{ACTUADORAS[tipo]} {nombre(w)} [{', '.join(reglas)}]")
        return "; ".join(partes)

    avisos = _unicos(f"{_corta(r['regla'])} en "
                     + (nombre(r["workload_id"]) if r["workload_id"] else str(r["cluster"]))
                     for r in confirmadas if "ALERT_ONLY" in r["acciones"])
    if propuestas:
        accion = "Acción de las reglas: " + frase(propuestas) + "."
    elif frenadas:
        accion = ("No hacer nada ahora: las reglas piden " + frase(frenadas)
                  + ", pero está bloqueado o no se puede aplicar.")
    elif avisos:
        accion = "No hacer nada: las reglas solo avisan."
    else:
        accion = "No hacer nada."
    if not hay_problema:
        resumen = "Ninguna regla pide actuar ni avisa." if not provisionales else (
            "Ninguna regla pide actuar. Bloqueo provisional, sin confirmar: "
            + ", ".join(_unicos(f"{_corta(r['regla'])} en {r['cluster']}" for r in provisionales))
            + ".")
    else:
        resumen = accion + (f" Avisos: {', '.join(avisos)}." if avisos else "")

    # Componente: el de las acciones propuestas; si no hay, el de las frenadas; si no, el avisado
    componente = None
    if hay_problema:
        implicados = _unicos(a["workload_id"] for a in (propuestas or frenadas)) or _unicos(
            r["workload_id"] for r in confirmadas if r["workload_id"])
        if implicados:
            sitios = _unicos(W[w]["cluster"] for w in implicados)
            componente = {"cluster": sitios[0] if len(sitios) == 1 else "varios",
                          "namespace": W[implicados[0]]["namespace"], "tipo": "Deployment",
                          "nombre": ", ".join(W[w]["nombre"] for w in implicados)}
        else:
            sitios = _unicos(r["cluster"] for r in confirmadas if r["cluster"])
            componente = {"cluster": sitios[0] if len(sitios) == 1 else "varios",
                          "namespace": None, "tipo": "Cluster", "nombre": ", ".join(sitios) or None}

    gravedades = [GRAVEDAD_ALERTA.get(a["gravedad"], "media") for a in c["alertas"]]
    if c["acciones"]:
        gravedades.append("alta")
    gravedad = max(gravedades, key=ORDEN_GRAVEDAD.index) if gravedades else "ninguna"

    evidencias = []
    for r in c["reglas"]:
        for e in r["evidencias"]:
            evidencias.append({
                "fuente": e["consulta"] or f"{e['metrica']} (calculada por el orquestador)",
                "dato": f"{_corta(r['regla'])}: {e['metrica']} = {e['valor']} "
                        f"({e['operador']} {e['umbral']})"})

    comandos = _unicos(k for a in propuestas for k in a["comandos"])
    secuencia = []
    if propuestas:
        est = config["stability"]
        periodo = config.get("auto", {}).get("interval_seconds", 10)
        secuencia.append({
            "paso": 1, "accion": frase(propuestas), "comandos": comandos,
            "comprobacion": f"Volver a evaluar las reglas cada {periodo} s: la regla deja de "
                            "cumplirse.",
            "si_no_mejora": "La escalera del orquestador espera "
                            f"{est['remediation_cooldown_seconds']} s entre acciones y sigue con "
                            "otro reinicio, más límites, más réplicas, mover a otro sitio, "
                            "deshacer el movimiento y aislar, según lo que permitan sus reglas."})

    falta = []
    if c["e01_no_evaluable"]:
        falta.append("E01 (fallo de conectividad) no es evaluable en "
                     + ", ".join(W[w]["nombre"] for w in c["e01_no_evaluable"])
                     + ": faltan la sonda directa al pod y la resolución del nombre desde un pod. "
                       "Si se cumpliera, bloquearía el reinicio.")
    sin_dato = sum(n for k, n in c["estados_consultas"].items() if k not in ("OK", "OK_DERIVED"))
    total = sum(c["estados_consultas"].values())
    motivos = _unicos(f"{_corta(r['regla'])}: {m}" for r in c["reglas"] for m in r["motivos"])
    return {
        "hay_problema": hay_problema,
        "resumen": resumen,
        "diagnostico": {
            "descripcion": "Reglas que se cumplen: "
                           + (", ".join(_unicos(r["regla"] for r in c["reglas"])) or "ninguna")
                           + ".",
            "causa_probable": ("Las reglas no buscan la causa raíz. Motivos declarados: "
                               + " | ".join(motivos)) if motivos and hay_problema
                              else "Sin problema según las reglas.",
            "evidencias": evidencias},
        "componente_afectado": componente,
        "gravedad": gravedad,
        "accion_propuesta": {"resumen": accion, "comandos": comandos, "secuencia": secuencia},
        "alternativas_descartadas": [
            {"accion": x, "motivo": m} for x, m in _unicos(
                (f"{ACTUADORAS[a['tipo']]} {nombre(a['workload_id'])} [{_corta(a['regla'])}]",
                 a["motivo"] or "sin motivo declarado") for a in frenadas)],
        "razonamiento": f"Reglas deterministas de P1, versión {c['version']}, evaluadas sobre el "
                        f"estado observado de {c['t']}. Sin IA. La confianza es fija (1.0).",
        "confianza": 1.0,
        "informacion_que_faltaria": falta,
        "consultas": [{"consulta": f"Catálogo de métricas del orquestador ({c['xk']})",
                       "hallazgo": f"{total - sin_dato} de {total} métricas con dato"}],
    }


# ---------------------------------------------------------------- herramienta (contrato del motor)

class ReglasP1:
    """Adaptador: cumple el contrato de motor/piezas.py. Lee los X_k que el motor va grabando."""

    nombre = "reglas_p1"

    def __init__(self):
        cargar_p1()
        self._esquema = json.loads(ESQUEMA.read_text(encoding="utf-8"))
        self._version = "p1-reglas/" + almacen.sha256(DIR_REGLAS / "rules.yaml")[:8]
        self._evaluadores: list[Evaluador] = []
        self._dir = None

    def preparar(self, dir_herramienta: Path, modo: str = "en_vivo") -> None:
        self.cerrar_evaluadores()
        self._dir = Path(dir_herramienta)
        self._dir_xk = self._dir.parent / "xk"
        self._ultimo = ""               # nombre del último X_k evaluado (empiezan por la hora)
        self._actual: dict[str, dict] = {}
        self._ciclos = 0
        self._ilegibles: list[str] = []
        self._evaluadores = [Evaluador(v) for v in VERSIONES]
        almacen.escribir_json(self._dir / "herramienta.json", {
            "herramienta": self.nombre, "version": self._version, "modelo": "reglas (sin IA)",
            "modo": modo, "actua": False,
            "respuesta_principal": VERSIONES[0],
            "versiones": {
                "tal_cual": "reglas de P1 sin cambios",
                "adaptada": [f"latencia: {LATENCIA_P1_MS} ms pasa a {LATENCIA_P3_MS} ms",
                             "Kepler neutralizado: potencia 0 W, kepler_up 1, H01 sin datos",
                             f"el client es el de {CLUSTER_CLIENT}"]},
            "sin_evaluar": ["E01: sonda directa al pod y DNS desde un pod",
                            "alcance de la API de cada cluster antes de actuar"],
            "confianza": "fija (1.0); no comparable con la de las IAs",
            "programa_sha256": almacen.sha256(Path(__file__)),
            "reglas_sha256": {f: almacen.sha256(DIR_REGLAS / f) for f in FICHEROS},
            "esquema_sha256": almacen.sha256(ESQUEMA)})

    def _avanzar(self, destino: Path, hasta: str | None = None) -> int:
        """Evalúa los X_k nuevos (hasta `hasta`, incluido) y añade un ciclo por línea a destino."""
        n = 0
        nuevos = [p for p in sorted(self._dir_xk.glob("*.json"))
                  if p.name > self._ultimo and (hasta is None or p.name <= hasta)]
        with open(destino, "x", encoding="utf-8") as f:
            for ruta in nuevos:
                self._ultimo = ruta.name
                try:
                    xk = json.loads(ruta.read_text(encoding="utf-8"))
                except ValueError as e:
                    self._ilegibles.append(f"{ruta.name}: {e}")
                    continue
                for ev in self._evaluadores:
                    c = ev.ciclo(xk, f"xk/{ruta.name}")
                    self._actual[ev.version] = c
                    f.write(json.dumps(_sin_consultas(c), ensure_ascii=False, default=str) + "\n")
                n += 1
        self._ciclos += n
        return n

    def responder(self, dir_instante: Path, hasta: str | None = None) -> dict:
        t0, reloj = almacen.ahora(), time.monotonic()
        dir_instante = Path(dir_instante)
        nuevos = self._avanzar(dir_instante / "transcripcion.jsonl", hasta)
        base = {"t_inicio": almacen.iso(t0), "n_comandos": 0, "n_denegados": 0,
                "coste_equiv_usd": 0.0, "version_herramienta": self._version,
                "modelo": "reglas (sin IA)", "ciclos_nuevos": nuevos}
        if not self._actual:
            return {**base, "estado": "ERROR", "respuesta": None, "t_fin": almacen.iso(
                almacen.ahora()), "error": "no hay ningún X_k que evaluar"}
        respuestas = {ev.version: a_respuesta(self._actual[ev.version], ev.config)
                      for ev in self._evaluadores}
        otra = respuestas["tal_cual"]
        almacen.escribir_json(dir_instante / "respuesta_tal_cual.json", otra)
        errores = json_schema_subset.validate(otra, self._esquema)
        return {**base, "estado": "COMPLETADA", "respuesta": respuestas["adaptada"],
                "t_fin": almacen.iso(almacen.ahora()),
                "duracion_s": round(time.monotonic() - reloj, 3),
                "xk_evaluado": self._actual["adaptada"]["xk"],
                "decision": {v: _decision(c) for v, c in self._actual.items()},
                "validacion_tal_cual": {"ok": not errores, "errores": errores[:50]},
                "error": None}

    def invocar(self, *, instante, hora_utc, inicio_guardia_utc, dir_instante, limite_s,
                cancelar) -> dict:
        return self.responder(dir_instante)

    def cerrar_evaluadores(self) -> None:
        for ev in self._evaluadores:
            ev.cerrar()
        self._evaluadores = []

    def cerrar(self) -> dict:
        """Evalúa lo que quede grabado después de la última pregunta y cierra."""
        if not self._evaluadores:
            return {"ciclos": 0}
        try:
            finales = self._avanzar(self._dir / "ciclos_finales.jsonl")
        finally:
            self.cerrar_evaluadores()
        return {"ciclos": self._ciclos, "ciclos_finales": finales, "ilegibles": self._ilegibles}


def _sin_consultas(c: dict) -> dict:
    """El ciclo para la transcripción: sin el texto de cada PromQL, que ya está en el X_k."""
    return {**c, "reglas": [
        {**{k: v for k, v in r.items() if k != "motivos"},
         "evidencias": [{k: v for k, v in e.items() if k != "consulta"} for e in r["evidencias"]]}
        for r in c["reglas"]]}


def _decision(c: dict) -> dict:
    """Lo que se compara entre herramientas, en corto: qué pide y qué reglas hay detrás."""
    def lista(estado):
        return _unicos(f"{a['tipo']}:{a['workload_id']}" for a in c["acciones"]
                       if a["estado"] == estado)
    return {"propuestas": lista("propuesta"), "bloqueadas": lista("bloqueada"),
            "no_aplicables": lista("no_aplicable"),
            "reglas": _unicos(r["regla"] for r in c["reglas"])}


# ---------------------------------------------------------------- sobre runs ya grabados

def evaluar_run(run_dir: Path, destino: Path, herramienta: ReglasP1) -> list[tuple[dict, dict]]:
    """Evalúa un run terminado y deja el resultado en `destino` (de una vez: temporal + rename)."""
    from motor.run_libre import _guardar_invocacion     # mismo guardado que el resto
    run = json.loads((run_dir / "run.json").read_text(encoding="utf-8"))
    esquema = json.loads(ESQUEMA.read_text(encoding="utf-8"))
    destino.parent.mkdir(parents=True, exist_ok=True)
    tmp = destino.parent / f".{destino.name}.tmp{os.getpid()}"
    hechas = []
    try:
        herramienta.preparar(tmp, modo="sobre_xk_grabados")
        herramienta._dir_xk = run_dir / "xk"
        for contexto in run.get("instantes") or []:
            if not contexto.get("xk_ref"):
                continue
            d = tmp / contexto["instante"]
            d.mkdir()
            res = herramienta.responder(d, hasta=Path(contexto["xk_ref"]).name)
            hechas.append((contexto, _guardar_invocacion(d, herramienta.nombre, contexto, res,
                                                         esquema)[0]))
        almacen.escribir_json(tmp / "sesion.json", herramienta.cerrar())
        os.rename(tmp, destino)
    except BaseException:
        herramienta.cerrar_evaluadores()
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    return hechas


def escribir_resumen(base: Path, campanas: Path) -> int:
    """Una fila por run × instante × versión, leída de lo guardado. Se regenera entera."""
    columnas = ["escenario", "run", "estado_run", "instante", "averia_activa", "version",
                "estado", "validacion_ok", "hay_problema", "gravedad", "propuestas", "bloqueadas",
                "reglas", "e01_no_evaluable", "xk"]
    filas = []
    for ruta in sorted(base.glob("*/run_*/reglas_p1/*/meta.json"), key=_orden):
        d, meta = ruta.parent, json.loads(ruta.read_text(encoding="utf-8"))
        run_dir = d.parent.parent
        run = json.loads((campanas / run_dir.relative_to(base) / "run.json").read_text("utf-8"))
        for version, fichero, val in (
                ("adaptada", "respuesta.json", meta.get("validacion")),
                ("tal_cual", "respuesta_tal_cual.json", meta.get("validacion_tal_cual"))):
            if not (d / fichero).is_file():
                continue
            r = json.loads((d / fichero).read_text(encoding="utf-8")) or {}
            dec = (meta.get("decision") or {}).get(version) or {}
            filas.append({
                "escenario": run_dir.parent.name, "run": run_dir.name,
                "estado_run": run.get("estado"), "instante": meta["instante"],
                "averia_activa": meta["averia_activa"], "version": version,
                "estado": meta["estado"], "validacion_ok": (val or {}).get("ok"),
                "hay_problema": r.get("hay_problema"), "gravedad": r.get("gravedad"),
                "propuestas": " ".join(dec.get("propuestas", [])),
                "bloqueadas": " ".join(dec.get("bloqueadas", [])),
                "reglas": " ".join(_corta(x) for x in dec.get("reglas", [])),
                "e01_no_evaluable": bool(r.get("informacion_que_faltaria")),
                "xk": meta.get("xk_evaluado")})
    tmp = base / f".reglas_p1_resumen.csv.tmp{os.getpid()}"
    with open(tmp, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=columnas)
        w.writeheader()
        w.writerows(filas)
    os.replace(tmp, base / "reglas_p1_resumen.csv")
    return len(filas)


def _orden(ruta: Path):
    """s2 antes que s10."""
    return [int(x) if x.isdigit() else x for x in re.split(r"(\d+)", str(ruta))]


def campana_en_marcha() -> str | None:
    """Busca un run_campaign.py vivo sin tocar el cerrojo del motor."""
    for p in Path("/proc").glob("[0-9]*/cmdline"):
        try:
            args = p.read_bytes().decode("utf-8", "replace").split("\0")
        except OSError:
            continue
        if any(a.endswith("motor/run_campaign.py") for a in args) and "python" in args[0]:
            return f"pid {p.parent.name}: {' '.join(args).strip()}"
    return None


def main(argv: list[str] | None = None, campanas: Path | None = None) -> int:
    p = argparse.ArgumentParser(description="Reglas de P1 sobre runs ya grabados (solo lee X_k)")
    p.add_argument("runs", nargs="*", help="s2 (todos sus runs) o s2/run_007")
    p.add_argument("--todos", action="store_true", help="todos los runs de campaigns/")
    p.add_argument("--en", type=Path, default=None,
                   help="escribe en esta carpeta en vez de dentro de cada run (pruebas)")
    p.add_argument("--rehacer", action="store_true",
                   help="recalcula los que ya estaban hechos sobre X_k grabados")
    args = p.parse_args(argv)
    campanas = campanas or almacen.DIR_CAMPANAS
    if bool(args.runs) == args.todos:
        p.error("di qué runs, o --todos")
    if (quien := campana_en_marcha()):
        print(f"NO ARRANCA: hay una campaña en marcha → {quien}")
        return 2
    os.nice(19 - os.nice(0))

    dirs = []
    for patron in (["*"] if args.todos else args.runs):
        hallados = [r.parent for r in campanas.glob(
            f"{patron}/run.json" if "/" in patron else f"{patron}/run_*/run.json")]
        if not hallados:
            print(f"no hay ningún run terminado en {patron}")
            return 2
        dirs += hallados
    base = args.en or campanas
    hechos = saltados = 0
    fallos = []
    herramienta = ReglasP1()
    for run_dir in sorted(set(dirs), key=_orden):
        rel = run_dir.relative_to(campanas)
        destino = base / rel / ReglasP1.nombre
        if destino.exists():
            ficha = json.loads((destino / "herramienta.json").read_text(encoding="utf-8"))
            # Lo que contestó en vivo dentro de una campaña es dato del run: nunca se rehace
            if not args.rehacer or ficha.get("modo") != "sobre_xk_grabados":
                saltados += 1
                continue
            shutil.rmtree(destino)
        try:
            evaluar_run(run_dir, destino, herramienta)
            hechos += 1
        except Exception as e:
            fallos.append(f"{rel}: {e!r}")
            print(f"FALLO {rel}: {e!r}", flush=True)
    filas = escribir_resumen(base, campanas)
    print(f"{hechos} runs evaluados · {saltados} ya estaban · {len(fallos)} con fallo · "
          f"{filas} filas en {base / 'reglas_p1_resumen.csv'}")
    return 1 if fallos else 0


if __name__ == "__main__":
    sys.exit(main())
