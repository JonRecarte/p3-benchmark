"""Colector de la observacion X_k de P3.

Procedencia: adaptado de p1-controller-hybrid/colector/collect_observations.py,
version p1-observation-collector/0.1.0 y formato p1-observation-snapshot/3.

Primero recoge de Prometheus el mismo snapshot que P1. Despues lo normaliza como X_k, anade la
topologia que puede acreditarse con las metricas y declara explicitamente que fuentes faltan.
No decide, no aprende, no actua y no contacta con Kubernetes, Karmada ni SSH.

Las consultas las hace este modulo: envia la misma peticion GET /api/v1/query que P0, pero valida
data.result y conserva el valor bruto, el instante de evaluacion, las series y el tipo de error.
Los default_if_missing del catalogo no se aplican: sin dato, el valor queda en null.

Uso:
  python collect_xk.py once
  python collect_xk.py periodic --period 10
"""

import argparse
import json
import math
import os
import re
import signal
import sys
import tempfile
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, wait
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit, urlunsplit

import requests
import yaml

import prometheus_data


XK_FORMAT_VERSION = "p3-xk/0.1"
PROMETHEUS_SNAPSHOT_FORMAT_VERSION = "p1-observation-snapshot/3"
# 0.1.1: X_k valido con consultas ERROR/NOT_QUERIED y derivadas NOT_COMPUTABLE, topologia NO_DATA
# si ningun workload esta ubicado, y X_k independiente del interprete que normaliza.
COLLECTOR_VERSION = "p3-xk-collector/0.1.1"
SOURCE_COLLECTOR_VERSION = "p1-observation-collector/0.1.0"

HERE = Path(__file__).resolve().parent
CONFIG_FILE = HERE / "config.yaml"
METRICS_FILE = HERE / "metrics.yaml"
CONTRACT_FILE = HERE.parent / "contracts" / "observation-contract.yaml"
DEFAULT_OUTPUT_DIR = HERE.parent / "observations"
DEFAULT_PERIOD_SECONDS = 10.0
STOP_FILE_NAME = "STOP"

# Con varias series se guardan como mucho estas; series_count conserva el total.
MAX_SERIES_KEPT = 8
MAX_ERROR_CHARS = 500
MAX_BODY_EXCERPT_CHARS = 300
# Tope del texto bruto que se retiene antes de redactar; muy por encima de los recortes finales.
MAX_RAW_TEXT_CHARS = 65536

PROMQL_COLLECTIONS = ("promql_scalar", "promql_label")
LOCAL_COLLECTIONS = ("derived", "internal")

# Tipo declarado en metrics.yaml -> unidad explicita. Separa a proposito percent (0-100) de
# ratio (uso/limite, 1.0 = en el limite, puede superar 1).
UNITS = {
    "percent": "percent_0_100",
    "ratio": "fraction_of_limit",
    "boolean": "boolean_0_1",
    "MiB": "mebibytes",
    "millicores": "millicores",
    "milliseconds": "milliseconds",
    "bits_per_second": "bits_per_second",
    "pages_per_second": "pages_per_second",
    "watts": "watts",
    "joules": "joules",
    "count": "count",
    "probes_per_minute": "probes_per_minute",
    "responses_per_minute": "responses_per_minute",
    "failures_per_minute": "failures_per_minute",
    "timeouts_per_minute": "timeouts_per_minute",
    "requests_per_minute": "requests_per_minute",
    "string": "text",
}

# Fuentes que X_k necesita, pero que este primer incremento aun no obtiene. Se representan con
# estado explicito para que su ausencia no se lea como un valor sano.
NOT_COLLECTED_SOURCES = (
    "action_history",
    "previous_placements",
    "live_configuration",
    "direct_http_probes",
    "dns_checks",
    "direct_connectivity",
)

# Informacion que no debe filtrarse al mecanismo de decision.
EXCLUDED_FROM_XK = (
    "activated_rules_and_rule_decisions",
    "arbitration_internal_state",
    "guardrail_internal_state",
    "effective_hysteresis_cooldowns_locks_and_authorizations",
)

INTERPRETATION_NOTES = [
    "Cada observacion procede de una consulta instantanea independiente. evaluation_time es el "
    "instante de evaluacion de Prometheus, no el del scrape: las metricas no son medidas "
    "simultaneas (ver collection.evaluation_time_range).",
    "Solo status=OK lleva un valor medido. NO_DATA, NON_FINITE, ERROR y NOT_QUERIED tienen "
    "value=null.",
    "Los default_if_missing del catalogo no se aplican: una metrica sin dato no recibe un valor "
    "por defecto.",
    "percent_0_100 esta en escala 0-100. fraction_of_limit es uso/limite (1.0 = en el limite) y "
    "puede superar 1.",
    "Con varias series, value toma la primera devuelta, como P0; Prometheus no garantiza su "
    "orden. Ver series_count y series.",
    "La observacion de Prometheus no contiene etiquetas de averia, t_inject, outcomes, historial de acciones, "
    "decisiones ni autorizaciones.",
]


# ============================================================
# Utilidades
# ============================================================

def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def iso_from_unix(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).isoformat(timespec="milliseconds")


def host_utc_offset() -> str:
    offset = datetime.now().astimezone().strftime("%z")
    return f"{offset[:3]}:{offset[3:]}" if len(offset) == 5 else offset


class XkValidationError(ValueError):
    """Indica que X_k no cumple observation-contract.yaml."""

    def __init__(self, errors: list[str]):
        self.errors = errors
        super().__init__("X_k no cumple el contrato:\n- " + "\n- ".join(errors))


def load_observation_contract(path: Path = CONTRACT_FILE) -> dict:
    with path.open("r", encoding="utf-8") as handle:
        contract = yaml.safe_load(handle)
    if not isinstance(contract, dict):
        raise ValueError(f"contrato vacio o invalido: {path}")
    return contract


def _missing_fields(value: dict, required: list[str]) -> list[str]:
    return [field for field in required if field not in value]


def _parse_timestamp(value, field: str, errors: list[str]):
    if not isinstance(value, str):
        errors.append(f"{field} debe ser una fecha en texto")
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        errors.append(f"{field} no es una fecha ISO 8601 valida")
        return None


def _validate_measured_value(item: dict, rules: dict, field: str, errors: list[str]) -> None:
    status = item.get("status")
    rule = rules.get(status)
    value = item.get("value")
    if rule == "required" and value is None:
        errors.append(f"{field}: status=OK exige value no nulo")
    elif rule == "null" and value is not None:
        errors.append(f"{field}: status={status} exige value nulo")


def _validate_series_count(item: dict, rules: dict, field: str, errors: list[str]) -> None:
    status = item.get("status")
    rule = rules.get(status)
    count = item.get("series_count")
    is_count = isinstance(count, int) and not isinstance(count, bool) and count >= 0
    if rule == "required" and not is_count:
        errors.append(f"{field}: status={status} exige series_count entero no negativo")
    elif rule == "null" and count is not None:
        errors.append(f"{field}: status={status} exige series_count nulo")
    elif rule == "optional" and count is not None and not is_count:
        errors.append(f"{field}: series_count debe ser nulo o un entero no negativo")


def topology_status(placements: dict) -> str:
    """OK si todas las ubicaciones son OK, NO_DATA si ninguna lo es, PARTIAL en otro caso."""
    located = sum(
        1 for placement in placements.values()
        if isinstance(placement, dict) and placement.get("status") == "OK"
    )
    if located == 0:
        return "NO_DATA"
    return "OK" if located == len(placements) else "PARTIAL"


def validate_xk(xk: dict, contract_file: Path = CONTRACT_FILE) -> dict:
    """Valida estructura y reglas semanticas basicas de X_k sin dependencias externas."""
    contract = load_observation_contract(contract_file)
    errors = []
    if not isinstance(xk, dict):
        raise XkValidationError(["la raiz debe ser un objeto"])

    top = contract["top_level"]
    required_top = top["required_fields"]
    allowed_top = set(required_top + top.get("optional_fields", []))
    errors.extend(f"falta el campo superior {name}" for name in _missing_fields(xk, required_top))
    errors.extend(f"campo superior no permitido: {name}" for name in xk if name not in allowed_top)

    if xk.get("format_version") != contract["xk_format_version"]:
        errors.append(
            f"format_version debe ser {contract['xk_format_version']!r}"
        )
    if not isinstance(xk.get("xk_id"), str) or not xk.get("xk_id", "").startswith("xk:"):
        errors.append("xk_id debe comenzar por 'xk:'")

    observed_at = _parse_timestamp(xk.get("observed_at"), "observed_at", errors)
    window = xk.get("observation_window")
    if not isinstance(window, dict):
        errors.append("observation_window debe ser un objeto")
        window = {}
    window_required = contract["observation_window"]["required_fields"]
    errors.extend(
        f"observation_window: falta {name}"
        for name in _missing_fields(window, window_required)
    )
    started_at = _parse_timestamp(window.get("started_at"), "observation_window.started_at", errors)
    finished_at = _parse_timestamp(window.get("finished_at"), "observation_window.finished_at", errors)
    if started_at and finished_at and started_at > finished_at:
        errors.append("observation_window.started_at no puede ser posterior a finished_at")
    if observed_at and finished_at and observed_at != finished_at:
        errors.append("observed_at debe coincidir con observation_window.finished_at")

    prometheus = xk.get("prometheus")
    if not isinstance(prometheus, dict):
        errors.append("prometheus debe ser un objeto")
        prometheus = {}
    prometheus_contract = contract["prometheus"]
    errors.extend(
        f"prometheus: falta {name}"
        for name in _missing_fields(prometheus, prometheus_contract["required_fields"])
    )
    if prometheus.get("format_version") != prometheus_contract["snapshot_format_version"]:
        errors.append(
            "prometheus.format_version debe ser "
            f"{prometheus_contract['snapshot_format_version']!r}"
        )
    if isinstance(xk.get("xk_id"), str) and prometheus.get("snapshot_id"):
        if xk["xk_id"] != f"xk:{prometheus['snapshot_id']}":
            errors.append("xk_id debe derivarse de prometheus.snapshot_id")

    observations = prometheus.get("observations")
    if not isinstance(observations, list):
        errors.append("prometheus.observations debe ser una lista")
        observations = []
    observation_contract = contract["observation"]
    observation_required = observation_contract["required_fields"]
    observation_statuses = observation_contract["allowed_statuses"]
    for index, obs in enumerate(observations):
        field = f"prometheus.observations[{index}]"
        if not isinstance(obs, dict):
            errors.append(f"{field} debe ser un objeto")
            continue
        errors.extend(f"{field}: falta {name}" for name in _missing_fields(obs, observation_required))
        errors.extend(f"{field}: campo no permitido {name}" for name in obs if name not in observation_required)
        if obs.get("status") not in observation_statuses:
            errors.append(f"{field}: status no permitido {obs.get('status')!r}")
        if obs.get("scope") not in observation_contract["scopes"]:
            errors.append(f"{field}: scope no permitido {obs.get('scope')!r}")
        if not isinstance(obs.get("metric"), str) or not obs.get("metric"):
            errors.append(f"{field}: metric debe ser texto no vacio")
        if not isinstance(obs.get("required"), bool):
            errors.append(f"{field}: required debe ser booleano")
        _validate_series_count(obs, observation_contract["series_count_rule"], field, errors)
        if not isinstance(obs.get("series"), list):
            errors.append(f"{field}: series debe ser una lista")
        if not isinstance(obs.get("series_truncated"), bool):
            errors.append(f"{field}: series_truncated debe ser booleano")
        _validate_measured_value(obs, observation_contract["value_rule"], field, errors)

    expected_counts = dict(Counter(obs.get("status") for obs in observations if isinstance(obs, dict)))
    if prometheus.get("status_counts") != expected_counts:
        errors.append("prometheus.status_counts no coincide con prometheus.observations")

    derived_metrics = prometheus.get("derived_metrics")
    if not isinstance(derived_metrics, list):
        errors.append("prometheus.derived_metrics debe ser una lista")
        derived_metrics = []
    derived_contract = contract["derived_metric"]
    workloads = {
        obs["workload_id"] for obs in observations
        if isinstance(obs, dict) and isinstance(obs.get("workload_id"), str)
    }
    allowed_derived = {
        f"{workload}_{template}"
        for workload in workloads
        for template in derived_contract["allowed_templates"]
    }
    for index, metric in enumerate(derived_metrics):
        field = f"prometheus.derived_metrics[{index}]"
        if not isinstance(metric, dict):
            errors.append(f"{field} debe ser un objeto")
            continue
        if metric.get("name") not in allowed_derived:
            errors.append(f"{field}: derivada no permitida en X_k: {metric.get('name')!r}")
        errors.extend(
            f"{field}: falta {name}"
            for name in _missing_fields(metric, derived_contract["required_fields"])
        )
        if metric.get("status") not in derived_contract["allowed_statuses"]:
            errors.append(f"{field}: status no permitido {metric.get('status')!r}")
        _validate_measured_value(metric, derived_contract["value_rule"], field, errors)

    topology = xk.get("topology")
    if not isinstance(topology, dict):
        errors.append("topology debe ser un objeto")
        topology = {}
    topology_contract = contract["topology"]
    errors.extend(
        f"topology: falta {name}"
        for name in _missing_fields(topology, topology_contract["required_fields"])
    )
    if topology.get("status") not in topology_contract["allowed_statuses"]:
        errors.append(f"topology.status no permitido: {topology.get('status')!r}")
    placements = topology.get("current_placements")
    if not isinstance(placements, dict):
        errors.append("topology.current_placements debe ser un objeto")
        placements = {}
    placement_statuses = topology_contract["placement_allowed_statuses"]
    for workload_id, placement in placements.items():
        field = f"topology.current_placements.{workload_id}"
        if not isinstance(placement, dict):
            errors.append(f"{field} debe ser un objeto")
            continue
        errors.extend(
            f"{field}: falta {name}"
            for name in _missing_fields(placement, topology_contract["placement_required_fields"])
        )
        if placement.get("status") not in placement_statuses:
            errors.append(f"{field}: status no permitido {placement.get('status')!r}")
        if placement.get("status") == "OK" and not placement.get("cluster_id"):
            errors.append(f"{field}: status=OK exige cluster_id")
    if (topology.get("status") in topology_contract["allowed_statuses"]
            and topology.get("status") != topology_status(placements)):
        errors.append(
            f"topology.status={topology.get('status')!r} no corresponde a las ubicaciones "
            f"(se esperaba {topology_status(placements)!r})"
        )

    additional = xk.get("additional_sources")
    if not isinstance(additional, dict):
        errors.append("additional_sources debe ser un objeto")
        additional = {}
    additional_contract = contract["additional_sources"]
    required_sources = set(additional_contract["required"])
    errors.extend(f"additional_sources: falta {name}" for name in sorted(required_sources - set(additional)))
    errors.extend(f"additional_sources: fuente no permitida {name}" for name in sorted(set(additional) - required_sources))
    for name, source in additional.items():
        field = f"additional_sources.{name}"
        if not isinstance(source, dict):
            errors.append(f"{field} debe ser un objeto")
            continue
        errors.extend(
            f"{field}: falta {item}"
            for item in _missing_fields(source, additional_contract["required_fields"])
        )
        if source.get("status") not in additional_contract["allowed_statuses"]:
            errors.append(f"{field}: status no permitido {source.get('status')!r}")
        if not isinstance(source.get("items"), list):
            errors.append(f"{field}.items debe ser una lista")

    excluded = xk.get("excluded_from_xk")
    required_excluded = contract["excluded_from_xk"]["required_values"]
    if not isinstance(excluded, list):
        errors.append("excluded_from_xk debe ser una lista")
    elif len(excluded) != len(set(excluded)) or set(excluded) != set(required_excluded):
        errors.append("excluded_from_xk debe contener exactamente los valores exigidos por el contrato")

    storage = xk.get("storage")
    if storage is not None and (
        not isinstance(storage, dict) or not isinstance(storage.get("relative_path"), str)
    ):
        errors.append("storage debe contener relative_path como texto")

    if errors:
        raise XkValidationError(errors)
    return xk


def sanitize_url(url: str) -> str:
    """Quita usuario y contrasena de la URL antes de registrarla."""
    parts = urlsplit(url)
    if parts.username is None and parts.password is None:
        return url
    host = parts.hostname or ""
    if parts.port:
        host = f"{host}:{parts.port}"
    return urlunsplit((parts.scheme, host, parts.path, parts.query, parts.fragment))


def truncate(text: str, limit: int = MAX_ERROR_CHARS) -> str:
    return text if len(text) <= limit else text[:limit] + "..."


# usuario[:clave]@ dentro de cualquier URL con esquema.
USERINFO_IN_URL = re.compile(r"(?i)\b([a-z][a-z0-9+.\-]*://)[^\s/?#@]+@")


def make_redactor(url: str):
    """Devuelve una funcion que quita credenciales de un texto que se va a registrar.

    Elimina el usuario[:clave]@ de cualquier URL y sustituye el usuario y la clave de la URL
    configurada (tal cual, decodificados y recodificados) donde aparezcan sueltos.
    """
    parts = urlsplit(url)
    secrets = set()
    for value in (parts.username, parts.password):
        if value:
            secrets.update({value, unquote(value), quote(unquote(value), safe="")})
    ordered = sorted(secrets, key=len, reverse=True)

    def redact(text: str) -> str:
        text = USERINFO_IN_URL.sub(r"\1", text)
        for secret in ordered:
            text = text.replace(secret, "[redacted]")
        return text

    return redact


def finalize_error_texts(errors: list, redact) -> None:
    """Unico punto donde se fijan los textos de error: primero se redacta y despues se recorta,
    para que un recorte nunca deje media credencial."""
    for error in errors:
        error["message"] = truncate(redact(error["message"]))
        if error.get("body_excerpt") is not None:
            error["body_excerpt"] = truncate(redact(error["body_excerpt"]), MAX_BODY_EXCERPT_CHARS)


# ============================================================
# Definiciones: metrics.yaml + config.yaml
# ============================================================

@dataclass
class Definitions:
    catalog: dict              # metrics.yaml
    expanded: dict             # salida de expand_metrics_catalog()
    clusters: list
    workloads: list
    prometheus_url: str        # valor de config.yaml; la CLI puede sustituirlo
    query_timeout_seconds: float
    parallel_queries: int
    precheck_timeout_seconds: float
    record: dict               # origen y recuentos que se incrustan en cada snapshot


def load_definitions(config_file: Path = CONFIG_FILE, metrics_file: Path = METRICS_FILE) -> Definitions:
    catalog = yaml.safe_load(metrics_file.read_text(encoding="utf-8"))
    config = yaml.safe_load(config_file.read_text(encoding="utf-8"))

    expanded = prometheus_data.expand_metrics_catalog(config, catalog)
    prom = config.get("prometheus", {})

    clusters = sorted(prometheus_data.get_enabled_clusters(config))
    workloads = sorted(prometheus_data.get_enabled_workloads(config))

    record = {
        "origin": "metrics.yaml y las funciones de prometheus_data.py proceden de "
                  "p0-controller-auto (commit f82abb9); config.yaml es del colector",
        "config_declared_version": config.get("version"),
        "p0_functions_used": [
            "prometheus_data.expand_metrics_catalog",
            "prometheus_data.get_enabled_clusters",
            "prometheus_data.get_enabled_workloads",
        ],
        "catalog": {
            "declared_version": catalog.get("version"),
            "global_metrics": len(catalog.get("global_metrics", {})),
            "cluster_metric_templates": len(catalog.get("cluster_metric_templates", {})),
            "workload_metric_templates": len(catalog.get("workload_metric_templates", {})),
            "derived_metric_templates": len(catalog.get("derived_metric_templates", {})),
            "enabled_clusters": clusters,
            "enabled_workloads": workloads,
            "expanded_entries": len(expanded),
            "prometheus_queries": sum(
                1 for m in expanded.values() if m.get("collection") in PROMQL_COLLECTIONS
            ),
        },
    }

    return Definitions(
        catalog=catalog,
        expanded=expanded,
        clusters=clusters,
        workloads=workloads,
        prometheus_url=str(prom.get("url", "")),
        query_timeout_seconds=float(prom.get("timeout_seconds", 5)),
        parallel_queries=max(1, int(prom.get("parallel_queries", 1))),
        precheck_timeout_seconds=float(prom.get("precheck_timeout_seconds", 2)),
        record=record,
    )


# ============================================================
# Consultas a Prometheus
# ============================================================

class InvalidResponse(Exception):
    """Respuesta HTTP 200 con un JSON que no tiene la forma de la API de Prometheus."""


def prometheus_query(prometheus_url: str, query: str, timeout: float) -> list:
    """Misma peticion que prometheus_query() de P0, validando data.result antes de extraerlo.

    P0 hace payload.get("data", {}).get("result", []): una respuesta "success" sin data o sin
    result se convertiria en una lista vacia, es decir, en NO_DATA. Aqui es InvalidResponse.
    """
    endpoint = prometheus_url.rstrip("/") + "/api/v1/query"
    response = requests.get(endpoint, params={"query": query}, timeout=timeout)
    response.raise_for_status()
    payload = response.json()

    if not isinstance(payload, dict):
        raise InvalidResponse(f"la respuesta no es un objeto JSON: {type(payload).__name__}")
    if payload.get("status") != "success":
        raise RuntimeError(f"Prometheus query failed: errorType={payload.get('errorType')!r}, "
                           f"error={payload.get('error')!r}")
    data = payload.get("data")
    if not isinstance(data, dict) or not isinstance(data.get("result"), list):
        raise InvalidResponse("respuesta 'success' sin data.result como lista")
    return data["result"]


def classify_error(exc: Exception) -> dict:
    """Clasifica la excepcion. Los textos se redactan y recortan en finalize_error_texts()."""
    http_status = None
    body_excerpt = None

    if isinstance(exc, InvalidResponse):
        kind = "invalid_response"
    elif isinstance(exc, requests.Timeout):
        kind = "timeout"
    elif isinstance(exc, requests.ConnectionError):
        kind = "connection"
    elif isinstance(exc, requests.HTTPError):
        kind = "http_status"
        if exc.response is not None:
            http_status = exc.response.status_code
            body_excerpt = (exc.response.text or "")[:MAX_RAW_TEXT_CHARS]
    elif isinstance(exc, requests.exceptions.JSONDecodeError):
        kind = "invalid_json"
    elif isinstance(exc, requests.RequestException):  # URL invalida, esquema ausente...
        kind = "request_error"
    elif isinstance(exc, ValueError):
        kind = "invalid_json"
    elif isinstance(exc, RuntimeError):      # prometheus_query: status != "success"
        kind = "prometheus_error"
    elif isinstance(exc, (AttributeError, TypeError, KeyError, IndexError)):
        kind = "invalid_response"
    else:
        kind = "unexpected"

    message = f"{type(exc).__name__}: {exc}"[:MAX_RAW_TEXT_CHARS]
    return {"kind": kind, "message": message, "http_status": http_status,
            "body_excerpt": body_excerpt}


def new_observation(name: str, metric_def: dict) -> dict:
    p0_type = metric_def.get("type")
    return {
        "metric": name,
        "scope": metric_def.get("template_scope") or "global",
        "cluster_id": metric_def.get("cluster_id"),
        "workload_id": metric_def.get("workload_id"),
        "template": metric_def.get("template_name"),
        "source": metric_def.get("source"),
        "p0_type": p0_type,
        "unit": UNITS.get(p0_type, f"unmapped:{p0_type}"),
        "collection": metric_def.get("collection"),
        "required": metric_def.get("required"),
        "query": metric_def.get("promql"),
        "status": "PENDING",
        "value": None,
        "raw_value": None,
        "no_data_reason": None,
        "error": None,
        "query_started_at": None,
        "query_finished_at": None,
        "query_duration_ms": None,
        "evaluation_time": None,
        "series_count": None,
        "series": [],
        "series_truncated": False,
    }


def set_error(obs: dict, kind: str, message: str) -> None:
    obs["status"] = "ERROR"
    obs["value"] = None
    obs["error"] = {"kind": kind, "message": message[:MAX_RAW_TEXT_CHARS], "http_status": None,
                    "body_excerpt": None}


def interpret_result(obs: dict, result, metric_def: dict) -> None:
    """Interpreta data.result como parse_prometheus_value() de P0, sin perder informacion.

    Igual que P0: escalar -> primera serie; etiqueta -> primera serie que tenga la etiqueta;
    NaN/Inf -> no es un dato. Diferencia: una muestra malformada es ERROR, no NO_DATA.
    """
    if not isinstance(result, list):
        set_error(obs, "invalid_response", f"data.result no es una lista: {type(result).__name__}")
        return

    obs["series_count"] = len(result)

    if not result:
        obs["status"] = "NO_DATA"
        obs["no_data_reason"] = "empty_result"
        return

    evaluation_ts = None
    series = []

    for index, item in enumerate(result):
        value = item.get("value") if isinstance(item, dict) else None
        labels = item.get("metric", {}) if isinstance(item, dict) else None
        valid = (
            isinstance(labels, dict)
            and isinstance(value, list)
            and len(value) == 2
            and isinstance(value[0], (int, float))
            and not isinstance(value[0], bool)
            and math.isfinite(value[0])
        )
        if not valid:
            set_error(obs, "invalid_response", f"serie {index} malformada: {item!r}")
            return
        if evaluation_ts is None:
            evaluation_ts = float(value[0])
        if index < MAX_SERIES_KEPT:
            series.append({"labels": labels, "raw_value": str(value[1])})

    obs["series"] = series
    obs["series_truncated"] = len(result) > MAX_SERIES_KEPT
    obs["evaluation_time"] = iso_from_unix(evaluation_ts)

    if metric_def.get("collection") == "promql_scalar":
        raw = str(result[0]["value"][1])
        obs["raw_value"] = raw
        try:
            parsed = float(raw)
        except ValueError:
            set_error(obs, "invalid_value", f"valor no numerico: {raw}")
            return
        if not math.isfinite(parsed):
            obs["status"] = "NON_FINITE"
            return
        obs["status"] = "OK"
        obs["value"] = parsed
        return

    label = metric_def.get("label")
    for item in result:
        if label in item["metric"]:
            obs["status"] = "OK"
            obs["value"] = item["metric"][label]
            obs["raw_value"] = item["metric"][label]
            return

    obs["status"] = "NO_DATA"
    obs["no_data_reason"] = "label_absent"


def query_observation(obs: dict, metric_def: dict, url: str, timeout: float) -> None:
    obs["query_started_at"] = utc_now_iso()
    started = time.monotonic()
    try:
        result = prometheus_query(url, obs["query"], timeout)
    except Exception as exc:
        obs["status"] = "ERROR"
        obs["error"] = classify_error(exc)
    else:
        try:
            interpret_result(obs, result, metric_def)
        except Exception as exc:
            set_error(obs, "unexpected", f"{type(exc).__name__}: {exc}")
    finally:
        obs["query_finished_at"] = utc_now_iso()
        obs["query_duration_ms"] = round((time.monotonic() - started) * 1000, 1)


def run_precheck(url: str, timeout: float) -> dict:
    """Misma comprobacion que check_prometheus_unreachable() de P0, pero registrada.

    Solo un fallo de conexion o un timeout cuentan como inalcanzable; un error de aplicacion
    deja consultar el catalogo, como en P0.
    """
    if timeout <= 0:
        return {"enabled": False, "reachable": None}

    record = {"enabled": True, "query": "vector(1)", "timeout_seconds": timeout,
              "started_at": utc_now_iso()}
    try:
        result = prometheus_query(url, "vector(1)", timeout)
        record["reachable"] = True
        record["error"] = None
        try:
            record["evaluation_time"] = iso_from_unix(float(result[0]["value"][0]))
        except Exception:
            record["evaluation_time"] = None
    except (requests.ConnectionError, requests.Timeout) as exc:
        record["reachable"] = False
        record["error"] = classify_error(exc)
    except Exception as exc:
        record["reachable"] = True
        record["error"] = classify_error(exc)
    record["finished_at"] = utc_now_iso()
    return record


def query_all(jobs: list, url: str, timeout: float, parallel: int) -> None:
    if not jobs:
        return
    workers = max(1, min(parallel, len(jobs)))
    with ThreadPoolExecutor(max_workers=workers) as executor:
        pending = {
            executor.submit(query_observation, obs, mdef, url, timeout)
            for obs, mdef in jobs
        }
        # Espera por tramos para que Ctrl+C se atienda durante capturas largas en Windows.
        while pending:
            _, pending = wait(pending, timeout=0.5)


# ============================================================
# Transformaciones locales (solo con valores medidos)
# ============================================================

def sum_of_observed(name: str, inputs: list, by_name: dict, unit: str, workload_id: str,
                    definition_source: str) -> dict:
    """Suma de metricas medidas. Si falta alguna entrada, no se calcula: nunca se toma como 0."""
    observed = [by_name.get(metric) for metric in inputs]
    missing = [metric for metric, obs in zip(inputs, observed)
               if obs is None or obs["status"] != "OK"]
    computable = not missing
    return {
        "name": name,
        "scope": "workload",
        "workload_id": workload_id,
        "definition_source": definition_source,
        "formula": " + ".join(inputs),
        "inputs": [{"metric": metric, "status": obs["status"] if obs else "ABSENT"}
                   for metric, obs in zip(inputs, observed)],
        "status": "OK" if computable else "NOT_COMPUTABLE",
        "value": sum(obs["value"] for obs in observed) if computable else None,
        "unit": unit,
        "missing_inputs": missing,
    }


def build_local_transformations(observations: list, defs: Definitions) -> list:
    """Las dos derivadas que declara metrics.yaml (derived_metric_templates)."""
    by_name = {obs["metric"]: obs for obs in observations}
    transformations = []
    for workload_id in defs.workloads:
        transformations.append(sum_of_observed(
            f"{workload_id}_request_loss_rate",
            [f"{workload_id}_error_rate", f"{workload_id}_timeout_rate"],
            by_name, "percent_0_100", workload_id,
            "metrics.yaml derived_metric_templates.request_loss_rate",
        ))
        transformations.append(sum_of_observed(
            f"{workload_id}_request_loss_per_min",
            [f"{workload_id}_failures_per_min", f"{workload_id}_timeouts_per_min"],
            by_name, "requests_per_minute", workload_id,
            "metrics.yaml derived_metric_templates.request_loss_per_min",
        ))
    return transformations


# ============================================================
# Snapshot
# ============================================================

def collect_snapshot(defs: Definitions, prometheus_url: str, *, timeout: float | None = None,
                     parallel: int | None = None, precheck_timeout: float | None = None,
                     mode: str = "once", run_id: str | None = None, sequence: int = 1,
                     period_seconds: float | None = None) -> dict:
    timeout = defs.query_timeout_seconds if timeout is None else timeout
    parallel = defs.parallel_queries if parallel is None else parallel
    precheck_timeout = defs.precheck_timeout_seconds if precheck_timeout is None else precheck_timeout
    safe_url = sanitize_url(prometheus_url)

    snapshot_id = str(uuid.uuid4())
    started_at = utc_now_iso()
    started = time.monotonic()

    observations = []
    jobs = []
    for name, metric_def in defs.expanded.items():
        collection = metric_def.get("collection")
        if collection in LOCAL_COLLECTIONS:
            continue
        obs = new_observation(name, metric_def)
        observations.append(obs)
        query = metric_def.get("promql")
        if collection not in PROMQL_COLLECTIONS:
            set_error(obs, "unsupported_collection", f"coleccion no soportada: {collection}")
        elif not query:
            set_error(obs, "missing_query", "la definicion no tiene promql")
        elif "{{" in query:
            set_error(obs, "unrendered_template", "la consulta conserva marcadores {{ }}")
        else:
            jobs.append((obs, metric_def))

    precheck = run_precheck(prometheus_url, precheck_timeout)

    if precheck.get("reachable") is False:
        for obs, _ in jobs:
            obs["status"] = "NOT_QUERIED"
            obs["error"] = {"kind": "prometheus_unreachable",
                            "message": "No consultada: el pre-check vector(1) no alcanzo Prometheus.",
                            "http_status": None, "body_excerpt": None}
    else:
        query_all(jobs, prometheus_url, timeout, parallel)

    for obs in observations:
        if obs["status"] == "PENDING":
            set_error(obs, "internal", "la consulta no termino")

    errors = [obs["error"] for obs in observations if obs["error"]]
    if precheck.get("error"):
        errors.append(precheck["error"])
    finalize_error_texts(errors, make_redactor(prometheus_url))

    # Solo la recogida: el snapshot se escribe despues y no puede medir su propia escritura.
    collection_duration = round(time.monotonic() - started, 3)
    evaluation_times = sorted(obs["evaluation_time"] for obs in observations if obs["evaluation_time"])
    evaluation_range = None
    if evaluation_times:
        earliest = datetime.fromisoformat(evaluation_times[0])
        latest = datetime.fromisoformat(evaluation_times[-1])
        evaluation_range = {"earliest": evaluation_times[0], "latest": evaluation_times[-1],
                            "spread_seconds": round((latest - earliest).total_seconds(), 3)}

    status_counts = {}
    for obs in observations:
        status_counts[obs["status"]] = status_counts.get(obs["status"], 0) + 1

    return {
        "format_version": PROMETHEUS_SNAPSHOT_FORMAT_VERSION,
        "snapshot_id": snapshot_id,
        "collector": {
            "version": SOURCE_COLLECTOR_VERSION,
            "python": sys.version.split()[0],
            "host_utc_offset": host_utc_offset(),
        },
        "collection": {
            "mode": mode,
            "run_id": run_id,
            "sequence": sequence,
            "period_seconds": period_seconds,
            "started_at": started_at,
            "finished_at": utc_now_iso(),
            "collection_duration_seconds": collection_duration,
            "prometheus_url": safe_url,
            "query_timeout_seconds": timeout,
            "parallel_queries": parallel,
            "evaluation_time_pinned": False,
            "precheck": precheck,
            "evaluation_time_range": evaluation_range,
        },
        "definitions": defs.record,
        "interpretation_notes": INTERPRETATION_NOTES,
        "status_counts": status_counts,
        "observations": observations,
        "local_transformations": build_local_transformations(observations, defs),
    }


# ============================================================
# Normalizacion X_k
# ============================================================

def build_topology(snapshot: dict) -> dict:
    """Extrae las ubicaciones que pueden acreditarse con metricas del snapshot."""
    placements = {}
    for obs in snapshot["observations"]:
        metric = obs.get("metric", "")
        workload_id = obs.get("workload_id")
        if not workload_id or not metric.endswith("_current_cluster"):
            continue
        placements[workload_id] = {
            "status": obs["status"],
            "cluster_id": obs["value"] if obs["status"] == "OK" else None,
            "evidence_metric": metric,
            "evaluation_time": obs.get("evaluation_time"),
        }

    return {"status": topology_status(placements), "current_placements": placements}


def build_xk(snapshot: dict) -> dict:
    """Construye un X_k reproducible a partir de un snapshot Prometheus de P1."""
    if snapshot.get("format_version") != PROMETHEUS_SNAPSHOT_FORMAT_VERSION:
        raise ValueError(
            "formato de snapshot no soportado: "
            f"{snapshot.get('format_version')!r}; se esperaba "
            f"{PROMETHEUS_SNAPSHOT_FORMAT_VERSION!r}"
        )

    collection = snapshot["collection"]
    snapshot_id = snapshot["snapshot_id"]
    missing_sources = {
        name: {"status": "NOT_COLLECTED", "items": []}
        for name in NOT_COLLECTED_SOURCES
    }
    xk = {
        "format_version": XK_FORMAT_VERSION,
        # La relacion uno-a-uno hace que reconstruir X_k desde el mismo snapshot conserve su ID.
        "xk_id": f"xk:{snapshot_id}",
        "observed_at": collection["finished_at"],
        "observation_window": {
            "started_at": collection["started_at"],
            "finished_at": collection["finished_at"],
            "evaluation_time_range": collection["evaluation_time_range"],
        },
        # Sin version del interprete: X_k es funcion pura del snapshot, asi que normalizar la misma
        # captura con otro Python produce los mismos bytes. La del interprete que capturo sigue en
        # prometheus.collector.python.
        "collector": {
            "version": COLLECTOR_VERSION,
            "source_component": {
                "path": "p1-controller-hybrid/colector/collect_observations.py",
                "version": SOURCE_COLLECTOR_VERSION,
            },
        },
        "prometheus": {
            "format_version": snapshot["format_version"],
            "snapshot_id": snapshot_id,
            "collector": snapshot["collector"],
            "collection": collection,
            "definitions": snapshot["definitions"],
            "interpretation_notes": snapshot["interpretation_notes"],
            "status_counts": snapshot["status_counts"],
            "observations": snapshot["observations"],
            "derived_metrics": snapshot["local_transformations"],
        },
        "topology": build_topology(snapshot),
        "additional_sources": missing_sources,
        "excluded_from_xk": list(EXCLUDED_FROM_XK),
    }
    return validate_xk(xk)


def collect_xk(defs: Definitions, prometheus_url: str, **kwargs) -> dict:
    """Consulta Prometheus y devuelve la observacion normalizada X_k."""
    return build_xk(collect_snapshot(defs, prometheus_url, **kwargs))


# ============================================================
# Escritura atomica
# ============================================================

def serialize(obj) -> bytes:
    # allow_nan=False: si se colase un NaN o Infinity, falla en vez de escribir JSON invalido.
    return (json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode("utf-8")


def replace_with_retry(src: str, dst: Path, attempts: int = 10) -> None:
    # En Windows os.replace falla si otro proceso tiene abierto el destino; se reintenta.
    for attempt in range(attempts):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if attempt == attempts - 1:
                raise
            time.sleep(0.05 * (attempt + 1))


def write_json_atomic(path: Path, obj) -> None:
    data = serialize(obj)  # antes de tocar el disco
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        replace_with_retry(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except FileNotFoundError:
            pass
        raise


def xk_relative_path(xk: dict) -> str:
    started = datetime.fromisoformat(xk["observation_window"]["started_at"])
    stamp = started.strftime("%Y%m%dT%H%M%S.") + f"{started.microsecond // 1000:03d}Z"
    snapshot_id = xk["prometheus"]["snapshot_id"]
    return f"xk/{started:%Y-%m-%d}/{stamp}_{snapshot_id[:8]}.json"


def publish(xk: dict, output_dir: Path) -> Path:
    """Escribe X_k y despues latest.json, ambos de forma atomica."""
    relative = xk_relative_path(xk)
    xk["storage"] = {"relative_path": relative}
    validate_xk(xk)
    path = output_dir / relative
    write_json_atomic(path, xk)
    write_json_atomic(output_dir / "latest.json", xk)
    return path


# ============================================================
# Modo periodico
# ============================================================

def wait_or_stop(stop: threading.Event, seconds: float, stop_file: Path | None) -> None:
    deadline = time.monotonic() + max(0.0, seconds)
    while not stop.is_set():
        if stop_file is not None and stop_file.exists():
            stop.set()
            return
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return
        stop.wait(min(0.5, remaining))


class CollectorFailed(RuntimeError):
    """El modo periodico se detuvo por fallos consecutivos, no por una parada pedida."""

    def __init__(self, captures: int, failures: int):
        super().__init__(f"{failures} fallos consecutivos tras {captures} captura(s)")
        self.captures = captures
        self.failures = failures


def run_periodic(capture, period: float, stop: threading.Event, *, max_captures: int | None = None,
                 stop_file: Path | None = None, log=None, max_consecutive_failures: int = 3) -> int:
    """Llama a capture(sequence) cada `period` segundos sin solapar capturas.

    Si una captura dura mas que el periodo, la siguiente empieza al terminar (no en paralelo).
    Ante una parada normal (evento, fichero de parada o max_captures) devuelve el numero de
    capturas intentadas; si se detiene por fallos consecutivos, lanza CollectorFailed.
    """
    log = log or print
    sequence = 0
    failures = 0
    while not stop.is_set():
        if stop_file is not None and stop_file.exists():
            break
        sequence += 1
        started = time.monotonic()
        try:
            capture(sequence)
            failures = 0
        except Exception as exc:
            failures += 1
            log(f"[{utc_now_iso()}] captura #{sequence} fallida: {type(exc).__name__}: {exc}")
            if failures >= max_consecutive_failures:
                log(f"{failures} fallos consecutivos: se detiene el colector.")
                raise CollectorFailed(sequence, failures)
        if max_captures is not None and sequence >= max_captures:
            break
        wait_or_stop(stop, period - (time.monotonic() - started), stop_file)
    return sequence


def install_stop_handlers(stop: threading.Event) -> None:
    def handler(signum, frame):
        if stop.is_set():
            raise KeyboardInterrupt
        stop.set()
        print("Parada solicitada: termina la captura en curso y sale "
              "(otra vez Ctrl+C para interrumpir).", flush=True)

    signal.signal(signal.SIGINT, handler)
    if hasattr(signal, "SIGBREAK"):
        signal.signal(signal.SIGBREAK, handler)


# ============================================================
# CLI
# ============================================================

def describe(xk: dict, path: Path) -> str:
    prometheus = xk["prometheus"]
    counts = " ".join(f"{k}={v}" for k, v in sorted(prometheus["status_counts"].items()))
    c = prometheus["collection"]
    return (f"[{c['started_at']}] #{c['sequence']} X_k {prometheus['snapshot_id'][:8]} "
            f"{counts} (recogida {c['collection_duration_seconds']} s) -> {path}")


def positive_float(text: str) -> float:
    value = float(text)
    if not math.isfinite(value) or value <= 0:
        raise argparse.ArgumentTypeError("debe ser un numero positivo")
    return value


def non_negative_float(text: str) -> float:
    value = float(text)
    if not math.isfinite(value) or value < 0:
        raise argparse.ArgumentTypeError("debe ser un numero >= 0")
    return value


def positive_int(text: str) -> int:
    value = int(text)
    if value < 1:
        raise argparse.ArgumentTypeError("debe ser un entero >= 1")
    return value


def valid_prometheus_url(url: str) -> bool:
    parts = urlsplit(url)
    return parts.scheme in ("http", "https") and bool(parts.hostname)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Colector de X_k de P3 (solo lecturas HTTP de Prometheus).")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--prometheus-url", default=os.environ.get("P3_PROMETHEUS_URL"),
                        help="URL base de Prometheus (por defecto P3_PROMETHEUS_URL o "
                             "prometheus.url de config.yaml)")
    common.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR,
                        help="directorio de snapshots y latest.json (por defecto %(default)s)")
    common.add_argument("--timeout", type=positive_float, default=None,
                        help="timeout por consulta en s (por defecto, prometheus.timeout_seconds)")
    common.add_argument("--parallel", type=positive_int, default=None,
                        help="consultas en paralelo (por defecto, prometheus.parallel_queries)")
    common.add_argument("--precheck-timeout", type=non_negative_float, default=None,
                        help="timeout del pre-check vector(1); 0 lo desactiva "
                             "(por defecto, prometheus.precheck_timeout_seconds)")

    sub = parser.add_subparsers(dest="mode", required=True)
    sub.add_parser("once", parents=[common], help="una sola captura")
    periodic = sub.add_parser("periodic", parents=[common], help="capturas periodicas hasta detenerlo")
    periodic.add_argument("--period", type=positive_float, default=DEFAULT_PERIOD_SECONDS,
                          help="segundos entre inicios de captura (por defecto %(default)s; p. ej. 60)")
    periodic.add_argument("--max-captures", type=positive_int, default=None,
                          help="detenerse tras N capturas")
    periodic.add_argument("--stop-file", type=Path, default=None,
                          help=f"si este fichero aparece, se detiene tras la captura en curso "
                               f"(por defecto <output-dir>/{STOP_FILE_NAME})")
    return parser


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    defs = load_definitions()

    prometheus_url = args.prometheus_url or defs.prometheus_url
    if not valid_prometheus_url(prometheus_url):
        print(f"URL de Prometheus no valida: {sanitize_url(prometheus_url)} "
              "(se espera http://host:puerto)", file=sys.stderr)
        return 2

    output_dir = args.output_dir.resolve()
    options = {"timeout": args.timeout, "parallel": args.parallel,
               "precheck_timeout": args.precheck_timeout}

    if args.mode == "once":
        xk = collect_xk(defs, prometheus_url, mode="once", **options)
        try:
            path = publish(xk, output_dir)
        except Exception as exc:
            print(f"No se pudo guardar X_k: {type(exc).__name__}: {exc}", file=sys.stderr)
            return 1
        print(describe(xk, path), flush=True)
        return 0

    stop_file = (args.stop_file or output_dir / STOP_FILE_NAME).resolve()
    if stop_file.exists():
        print(f"Existe {stop_file}: borralo antes de arrancar el modo periodico.", file=sys.stderr)
        return 2

    run_id = str(uuid.uuid4())
    stop = threading.Event()
    install_stop_handlers(stop)
    print(f"Colector periodico {run_id[:8]}: periodo {args.period} s, Prometheus "
          f"{sanitize_url(prometheus_url)}, salida {output_dir}", flush=True)
    print(f"Para detenerlo: Ctrl+C aqui, o crea {stop_file}", flush=True)

    def capture(sequence: int) -> None:
        cycle_started = time.monotonic()
        xk = collect_xk(defs, prometheus_url, mode="periodic", run_id=run_id,
                        sequence=sequence, period_seconds=args.period, **options)
        path = publish(xk, output_dir)
        # El ciclo completo (recogida + escritura) solo se conoce aqui, despues de publicar.
        cycle = time.monotonic() - cycle_started
        line = f"{describe(xk, path)} | ciclo completo {cycle:.3f} s"
        if cycle > args.period:
            line += f", excede el periodo de {args.period:g} s en {cycle - args.period:.3f} s"
        print(line, flush=True)

    failed = None
    try:
        count = run_periodic(capture, args.period, stop, max_captures=args.max_captures,
                             stop_file=stop_file)
    except CollectorFailed as exc:
        failed = exc
    if stop_file.exists():
        stop_file.unlink()
        print(f"Fichero de parada {stop_file} atendido y borrado.", flush=True)
    if failed is not None:
        print(f"Colector detenido por error: {failed}.", file=sys.stderr, flush=True)
        return 1
    print(f"Colector detenido tras {count} captura(s).", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
