"""Validacion comun de DecisionRequest y DecisionResponse.

Comprueba estructura, referencias y coherencia semantica. No arbitra, no autoriza y no ejecuta.
La etapa sintactica aplica los JSON Schema de contracts/ con json_schema_subset.py.
"""

import argparse
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import yaml


HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
COLECTOR_DIR = ROOT / "colector"
for directory in (HERE, COLECTOR_DIR):
    if str(directory) not in sys.path:
        sys.path.insert(0, str(directory))

import collect_xk
import json_schema_subset


REQUEST_SCHEMA_FILE = ROOT / "contracts" / "decision-request.schema.json"
RESPONSE_SCHEMA_FILE = ROOT / "contracts" / "decision-response.schema.json"
ACTION_CATALOG_FILE = ROOT / "contracts" / "action-catalog.yaml"
VALIDATION_FORMAT_VERSION = "p3-decision-validation/0.1"


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def load_json(path: Path) -> dict:
    with path.open("r", encoding="utf-8") as handle:
        value = json.load(handle)
    if not isinstance(value, dict):
        raise ValueError(f"se esperaba un objeto JSON en {path}")
    return value


def load_yaml(path: Path) -> dict:
    with path.open("r", encoding="utf-8") as handle:
        value = yaml.safe_load(handle)
    if not isinstance(value, dict):
        raise ValueError(f"se esperaba un objeto YAML en {path}")
    return value


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def resolve_json_pointer(document, pointer: str):
    if pointer == "":
        return document
    if not isinstance(pointer, str) or not pointer.startswith("/"):
        raise KeyError(pointer)
    current = document
    for encoded in pointer[1:].split("/"):
        token = encoded.replace("~1", "/").replace("~0", "~")
        if isinstance(current, list):
            if not token.isdigit():
                raise KeyError(pointer)
            current = current[int(token)]
        elif isinstance(current, dict):
            current = current[token]
        else:
            raise KeyError(pointer)
    return current


class Issues:
    def __init__(self):
        self.errors = []
        self.warnings = []

    def error(self, stage: str, code: str, path: str, message: str) -> None:
        self.errors.append(
            {"stage": stage, "code": code, "path": path, "message": message}
        )

    def warning(self, stage: str, code: str, path: str, message: str) -> None:
        self.warnings.append(
            {"stage": stage, "code": code, "path": path, "message": message}
        )


# Codigo de cada palabra clave de JSON Schema. Los tres primeros conservan los codigos que la etapa
# sintactica ya emitia antes de aplicar el esquema completo.
SCHEMA_CODES = {
    "required": "MISSING_FIELD",
    "additionalProperties": "UNKNOWN_FIELD",
    "const": "SCHEMA_CONST",
    "enum": "SCHEMA_ENUM",
    "format": "SCHEMA_FORMAT",
    "pattern": "SCHEMA_PATTERN",
    "minLength": "SCHEMA_MIN_LENGTH",
    "maxLength": "SCHEMA_MAX_LENGTH",
    "minimum": "SCHEMA_MINIMUM",
    "maximum": "SCHEMA_MAXIMUM",
    "minItems": "SCHEMA_MIN_ITEMS",
    "uniqueItems": "SCHEMA_UNIQUE_ITEMS",
    "maxProperties": "SCHEMA_MAX_PROPERTIES",
    "oneOf": "SCHEMA_ONE_OF",
    "false": "SCHEMA_FALSE",
}


def schema_error_code(error: dict) -> str:
    if error["keyword"] == "type":
        expected = error.get("expected") or []
        if expected == ["object"]:
            return "INVALID_OBJECT"
        if expected == ["array"]:
            return "INVALID_ARRAY"
        return "INVALID_TYPE"
    return SCHEMA_CODES.get(error["keyword"], "SCHEMA_VIOLATION")


def check_schema(document, schema: dict, name: str, issues: Issues) -> None:
    """Etapa sintactica: el documento debe cumplir su JSON Schema completo."""
    for error in json_schema_subset.validate(document, schema):
        issues.error("syntactic", schema_error_code(error), f"/{name}{error['path']}", error["message"])


def verify_artifact(reference: dict, package_dir: Path, path: str, issues: Issues) -> None:
    if not isinstance(reference, dict):
        issues.error("referential", "INVALID_ARTIFACT", path, "la referencia debe ser un objeto")
        return
    relative = reference.get("path")
    expected_hash = reference.get("sha256")
    if not isinstance(relative, str) or not relative:
        issues.error("referential", "INVALID_ARTIFACT_PATH", f"{path}/path", "ruta ausente o invalida")
        return
    candidate = (package_dir / relative).resolve()
    try:
        candidate.relative_to(package_dir.resolve())
    except ValueError:
        issues.error("referential", "ARTIFACT_OUTSIDE_PACKAGE", f"{path}/path", "la ruta sale del paquete")
        return
    if not candidate.is_file():
        issues.error("referential", "ARTIFACT_NOT_FOUND", f"{path}/path", "el artefacto no existe")
        return
    if not isinstance(expected_hash, str) or sha256_file(candidate) != expected_hash:
        issues.error("referential", "HASH_MISMATCH", f"{path}/sha256", "el SHA-256 no coincide")


def known_workloads(xk: dict) -> set[str]:
    return {
        obs["workload_id"]
        for obs in xk.get("prometheus", {}).get("observations", [])
        if isinstance(obs, dict) and obs.get("workload_id")
    }


def known_clusters(xk: dict) -> set[str]:
    clusters = set()
    catalog = xk.get("prometheus", {}).get("definitions", {}).get("catalog", {})
    clusters.update(catalog.get("enabled_clusters", []))
    for placement in xk.get("topology", {}).get("current_placements", {}).values():
        if isinstance(placement, dict) and placement.get("cluster_id"):
            clusters.add(placement["cluster_id"])
    return clusters


def check_references(
    request: dict,
    response: dict,
    xk: dict,
    catalog: dict,
    package_dir: Path | None,
    issues: Issues,
) -> None:
    if response.get("request_id") != request.get("request_id"):
        issues.error("referential", "REQUEST_ID_MISMATCH", "/response/request_id", "no coincide con DecisionRequest")
    if response.get("decision_id") != request.get("decision_id"):
        issues.error("referential", "DECISION_ID_MISMATCH", "/response/decision_id", "no coincide con DecisionRequest")

    observation = request.get("observation", {})
    if not isinstance(observation, dict):
        observation = {}
    request_catalog = request.get("action_catalog", {})
    if not isinstance(request_catalog, dict):
        request_catalog = {}
    if observation.get("xk_id") != xk.get("xk_id"):
        issues.error("referential", "XK_ID_MISMATCH", "/request/observation/xk_id", "no coincide con X_k")
    if observation.get("format_version") != xk.get("format_version"):
        issues.error("referential", "XK_VERSION_MISMATCH", "/request/observation/format_version", "no coincide con X_k")
    if request_catalog.get("version") != catalog.get("catalog_version"):
        issues.error("referential", "CATALOG_VERSION_MISMATCH", "/request/action_catalog/version", "no coincide con el catalogo")
    if response.get("action_catalog_version") != catalog.get("catalog_version"):
        issues.error("referential", "RESPONSE_CATALOG_MISMATCH", "/response/action_catalog_version", "no coincide con el catalogo")

    if package_dir is not None:
        observation_contract = observation.get("contract", {})
        if not isinstance(observation_contract, dict):
            observation_contract = {}
        artifact_refs = [
            (observation.get("artifact"), "/request/observation/artifact"),
            (observation_contract.get("artifact"), "/request/observation/contract/artifact"),
            (request_catalog.get("artifact"), "/request/action_catalog/artifact"),
            (response.get("raw_response"), "/response/raw_response"),
        ]
        for reference, path in artifact_refs:
            verify_artifact(reference, package_dir, path, issues)

    workloads = known_workloads(xk)
    clusters = known_clusters(xk)
    actions = catalog.get("actions", {})
    candidates = response.get("candidates", [])
    if not isinstance(candidates, list):
        candidates = []
    for index, candidate in enumerate(candidates):
        if not isinstance(candidate, dict):
            continue
        path = f"/response/candidates/{index}"
        action_id = candidate.get("action_id")
        if action_id not in actions:
            issues.error("referential", "UNKNOWN_ACTION", f"{path}/action_id", "no existe en el catalogo")
        target = candidate.get("target")
        if isinstance(target, dict) and target.get("workload_id") not in workloads:
            issues.error("referential", "UNKNOWN_WORKLOAD", f"{path}/target/workload_id", "no existe en X_k")
        destination = candidate.get("parameters", {}).get("destination_cluster") if isinstance(candidate.get("parameters"), dict) else None
        if destination is not None and destination not in clusters:
            issues.error("referential", "UNKNOWN_CLUSTER", f"{path}/parameters/destination_cluster", "no existe en la topologia conocida")
        for evidence_index, evidence in enumerate(candidate.get("evidence", [])):
            evidence_path = f"{path}/evidence/{evidence_index}"
            if not isinstance(evidence, dict) or evidence.get("xk_id") != xk.get("xk_id"):
                issues.error("referential", "EVIDENCE_XK_MISMATCH", f"{evidence_path}/xk_id", "no referencia el X_k recibido")
                continue
            try:
                resolve_json_pointer(xk, evidence.get("pointer"))
            except (KeyError, IndexError, TypeError, ValueError):
                issues.error("referential", "EVIDENCE_NOT_FOUND", f"{evidence_path}/pointer", "JSON Pointer inexistente en X_k")


def check_parameter_value(value, specification: dict) -> bool:
    expected_type = specification.get("type")
    if expected_type == "integer":
        return isinstance(value, int) and not isinstance(value, bool) and value >= specification.get("minimum", value)
    if expected_type == "string":
        return isinstance(value, str) and len(value) >= specification.get("min_length", 0)
    return True


def check_semantics(request: dict, response: dict, catalog: dict, issues: Issues) -> None:
    constraints = request.get("experimental_constraints", {})
    if not isinstance(constraints, dict):
        constraints = {}
    if constraints.get("execution_allowed") is not False:
        issues.error("semantic", "EXECUTION_NOT_DISABLED", "/request/experimental_constraints/execution_allowed", "debe ser false")
    if constraints.get("cluster_write_allowed") is not False:
        issues.error("semantic", "CLUSTER_WRITE_NOT_DISABLED", "/request/experimental_constraints/cluster_write_allowed", "debe ser false")
    if response.get("executed") is not False:
        issues.error("semantic", "EXECUTED_RESPONSE", "/response/executed", "DecisionResponse no puede declarar ejecucion")
    if response.get("outcome") is not None:
        issues.error("semantic", "OUTCOME_IN_RESPONSE", "/response/outcome", "DecisionResponse no contiene outcomes")

    response_candidates = response.get("candidates", [])
    if not isinstance(response_candidates, list):
        response_candidates = []
    candidates = [item for item in response_candidates if isinstance(item, dict)]
    ranks = [item.get("rank") for item in candidates]
    if any(not isinstance(rank, int) or isinstance(rank, bool) or rank < 1 for rank in ranks):
        issues.error("semantic", "INVALID_RANK", "/response/candidates", "todos los ranks deben ser enteros >= 1")
    elif sorted(ranks) != list(range(1, len(ranks) + 1)):
        issues.error("semantic", "NON_CONTIGUOUS_RANKS", "/response/candidates", "los ranks deben ser unicos y consecutivos")
    candidate_ids = [item.get("candidate_id") for item in candidates]
    if len(candidate_ids) != len(set(candidate_ids)):
        issues.error("semantic", "DUPLICATE_CANDIDATE_ID", "/response/candidates", "candidate_id debe ser unico")

    actions = catalog.get("actions", {})
    for index, candidate in enumerate(candidates):
        path = f"/response/candidates/{index}"
        action = actions.get(candidate.get("action_id"))
        if action is None:
            continue
        target = candidate.get("target")
        if action["target"]["required"] and not isinstance(target, dict):
            issues.error("semantic", "TARGET_REQUIRED", f"{path}/target", "la actuacion exige un workload")
        parameters = candidate.get("parameters")
        if not isinstance(parameters, dict):
            issues.error("semantic", "INVALID_PARAMETERS", f"{path}/parameters", "debe ser un objeto")
            continue
        specification = action["parameters"]
        required = set(specification["required"])
        allowed = set(specification["properties"])
        for name in sorted(required - set(parameters)):
            issues.error("semantic", "MISSING_PARAMETER", f"{path}/parameters/{name}", "parametro obligatorio ausente")
        for name in sorted(set(parameters) - allowed):
            issues.error("semantic", "UNKNOWN_PARAMETER", f"{path}/parameters/{name}", "parametro no permitido")
        for name in sorted(set(parameters) & allowed):
            if not check_parameter_value(parameters[name], specification["properties"][name]):
                issues.error("semantic", "INVALID_PARAMETER", f"{path}/parameters/{name}", "valor incompatible con el catalogo")
        confidence = candidate.get("confidence")
        if confidence is not None and (not isinstance(confidence, (int, float)) or isinstance(confidence, bool) or not 0 <= confidence <= 1):
            issues.error("semantic", "INVALID_CONFIDENCE", f"{path}/confidence", "debe estar entre 0 y 1 o ser null")
        if not candidate.get("evidence"):
            issues.error("semantic", "EVIDENCE_REQUIRED", f"{path}/evidence", "cada candidato necesita evidencia")

    if any(item.get("action_id") == "REQUEST_OBSERVATION" for item in candidates):
        if not response.get("requested_observations"):
            issues.error("semantic", "OBSERVATION_REQUEST_EMPTY", "/response/requested_observations", "REQUEST_OBSERVATION exige al menos una observacion solicitada")

    recommendations = response.get("unmapped_recommendations", [])
    if not isinstance(recommendations, list):
        recommendations = []
    for index, recommendation in enumerate(recommendations):
        if not isinstance(recommendation, dict) or recommendation.get("execution_supported") is not False:
            issues.error("semantic", "UNMAPPED_EXECUTABLE", f"/response/unmapped_recommendations/{index}/execution_supported", "debe ser false")

    performance = response.get("performance", {})
    if not isinstance(performance, dict):
        performance = {}
    tokens = performance.get("tokens")
    if isinstance(tokens, dict) and all(isinstance(tokens.get(name), int) for name in ("input", "output", "total")):
        if tokens["total"] != tokens["input"] + tokens["output"]:
            issues.error("semantic", "TOKEN_TOTAL_MISMATCH", "/response/performance/tokens/total", "debe ser input + output")


def validate_decision(
    *,
    request: dict,
    response: dict,
    xk: dict,
    catalog: dict,
    package_dir: Path | None = None,
    checked_at: str | None = None,
) -> dict:
    issues = Issues()
    request_schema = load_json(REQUEST_SCHEMA_FILE)
    response_schema = load_json(RESPONSE_SCHEMA_FILE)

    check_schema(request, request_schema, "request", issues)
    check_schema(response, response_schema, "response", issues)
    try:
        collect_xk.validate_xk(xk)
    except collect_xk.XkValidationError as exc:
        for message in exc.errors:
            issues.error("syntactic", "INVALID_XK", "/xk", message)

    check_references(request, response, xk, catalog, package_dir, issues)
    check_semantics(request, response, catalog, issues)

    stages = {}
    for stage in ("syntactic", "referential", "semantic"):
        stage_errors = sum(error["stage"] == stage for error in issues.errors)
        stage_warnings = sum(warning["stage"] == stage for warning in issues.warnings)
        stages[stage] = {
            "status": "PASSED" if stage_errors == 0 else "FAILED",
            "error_count": stage_errors,
            "warning_count": stage_warnings,
        }
    return {
        "format_version": VALIDATION_FORMAT_VERSION,
        "checked_at": checked_at or utc_now_iso(),
        "request_id": request.get("request_id"),
        "response_id": response.get("response_id"),
        "status": "PASSED" if not issues.errors else "FAILED",
        "stages": stages,
        "errors": issues.errors,
        "warnings": issues.warnings,
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Valida DecisionRequest y DecisionResponse sin ejecutar acciones.")
    parser.add_argument("--request", type=Path, required=True)
    parser.add_argument("--response", type=Path, required=True)
    parser.add_argument("--xk", type=Path, required=True)
    parser.add_argument("--catalog", type=Path, default=ACTION_CATALOG_FILE)
    parser.add_argument("--package-dir", type=Path, default=None)
    parser.add_argument("--output", type=Path, required=True)
    return parser


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    try:
        report = validate_decision(
            request=load_json(args.request),
            response=load_json(args.response),
            xk=load_json(args.xk),
            catalog=load_yaml(args.catalog),
            package_dir=args.package_dir.resolve() if args.package_dir else args.request.resolve().parent,
        )
        collect_xk.write_json_atomic(args.output, report)
    except Exception as exc:
        print(f"No se pudo validar: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    print(f"{report['status']}: {len(report['errors'])} error(es), {len(report['warnings'])} aviso(s)")
    return 0 if report["status"] == "PASSED" else 1


if __name__ == "__main__":
    raise SystemExit(main())
