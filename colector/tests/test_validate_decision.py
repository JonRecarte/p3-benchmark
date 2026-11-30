import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path

import yaml


ROOT = Path(__file__).resolve().parents[2]
for directory in (ROOT / "colector", ROOT / "validation", ROOT / "colector" / "tests"):
    if str(directory) not in sys.path:
        sys.path.insert(0, str(directory))

import collect_xk
import validate_decision as validator
from test_collect_xk import snapshot


def write(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(value, str):
        path.write_text(value, encoding="utf-8")
    else:
        path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")


def artifact(path: Path, package: Path, media_type: str) -> dict:
    return {
        "path": path.relative_to(package).as_posix(),
        "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        "media_type": media_type,
    }


class ValidateDecisionTests(unittest.TestCase):
    def fixtures(self, package: Path):
        source = snapshot()
        source["definitions"]["catalog"]["enabled_clusters"] = ["edge", "fog", "cloud"]
        xk = collect_xk.build_xk(source)
        xk_path = package / "observations" / "xk.json"
        contract_path = package / "contracts" / "observation-contract.yaml"
        catalog_path = package / "contracts" / "action-catalog.yaml"
        raw_path = package / "raw-response.json"
        write(xk_path, xk)
        contract_path.parent.mkdir(parents=True, exist_ok=True)
        contract_path.write_bytes((ROOT / "contracts" / "observation-contract.yaml").read_bytes())
        catalog_path.write_bytes((ROOT / "contracts" / "action-catalog.yaml").read_bytes())
        write(raw_path, {"proposal": "NO_ACTION"})
        catalog = yaml.safe_load(catalog_path.read_text(encoding="utf-8"))

        request = {
            "format_version": "p3-decision-request/0.1",
            "request_id": "request-001",
            "experiment_id": "E01-01",
            "run_id": "run-001",
            "decision_id": "decision-001",
            "created_at": "2026-11-17T10:00:00+00:00",
            "observation": {
                "xk_id": xk["xk_id"],
                "format_version": xk["format_version"],
                "observed_at": xk["observed_at"],
                "window": {
                    "started_at": xk["observation_window"]["started_at"],
                    "finished_at": xk["observation_window"]["finished_at"],
                },
                "artifact": artifact(xk_path, package, "application/json"),
                "contract": {
                    "version": "p3-observation-contract/0.1",
                    "artifact": artifact(contract_path, package, "application/yaml"),
                },
            },
            "action_catalog": {
                "version": "p3-action-catalog/0.1",
                "artifact": artifact(catalog_path, package, "application/yaml"),
            },
            "declarative_context": [],
            "allowed_context": {
                "history_scope": "xk_embedded_only",
                "external_observation_queries_allowed": False,
            },
            "experimental_constraints": {
                "mode": "read_only",
                "cluster_read_allowed": False,
                "cluster_write_allowed": False,
                "execution_allowed": False,
            },
        }
        response = {
            "format_version": "p3-decision-response/0.1",
            "response_id": "response-001",
            "request_id": "request-001",
            "decision_id": "decision-001",
            "produced_at": "2026-11-17T10:00:01+00:00",
            "response_status": "COMPLETED",
            "mechanism": {
                "mechanism_id": "rules-p1",
                "mechanism_version": "test",
                "adapter_version": "test",
                "model": None,
            },
            "action_catalog_version": "p3-action-catalog/0.1",
            "candidates": [
                {
                    "candidate_id": "candidate-001",
                    "rank": 1,
                    "action_id": "NO_ACTION",
                    "target": None,
                    "parameters": {},
                    "score": None,
                    "confidence": None,
                    "rationale": "No hay degradacion observable.",
                    "evidence": [
                        {"xk_id": xk["xk_id"], "pointer": "/prometheus/status_counts/OK"}
                    ],
                }
            ],
            "uncertainties": [],
            "requested_observations": [],
            "unmapped_recommendations": [],
            "raw_response": artifact(raw_path, package, "application/json"),
            "performance": {"latency_ms": 10, "tokens": None, "cost": None},
            "validation": {"status": "NOT_RUN", "errors": [], "warnings": []},
            "executed": False,
            "outcome": None,
        }
        return request, response, xk, catalog

    def validate(self, mutator=None):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        package = Path(temporary.name)
        request, response, xk, catalog = self.fixtures(package)
        if mutator:
            mutator(request, response, xk, catalog)
        return validator.validate_decision(
            request=request,
            response=response,
            xk=xk,
            catalog=catalog,
            package_dir=package,
            checked_at="2026-11-17T10:00:02+00:00",
        )

    def test_valid_decision_passes_all_three_stages(self):
        report = self.validate()

        self.assertEqual(report["status"], "PASSED")
        self.assertEqual(report["errors"], [])
        self.assertTrue(all(stage["status"] == "PASSED" for stage in report["stages"].values()))

    def test_rejects_response_for_another_request(self):
        report = self.validate(lambda request, response, *_: response.update(request_id="other"))

        self.assertEqual(report["status"], "FAILED")
        self.assertIn("REQUEST_ID_MISMATCH", {error["code"] for error in report["errors"]})

    def test_rejects_unknown_action(self):
        report = self.validate(
            lambda request, response, *_: response["candidates"][0].update(action_id="DELETE_CLUSTER")
        )

        self.assertIn("UNKNOWN_ACTION", {error["code"] for error in report["errors"]})

    def test_rejects_evidence_that_does_not_exist(self):
        report = self.validate(
            lambda request, response, *_: response["candidates"][0]["evidence"][0].update(
                pointer="/does/not/exist"
            )
        )

        self.assertIn("EVIDENCE_NOT_FOUND", {error["code"] for error in report["errors"]})

    def test_rejects_execution_claim(self):
        report = self.validate(lambda request, response, *_: response.update(executed=True))

        self.assertIn("EXECUTED_RESPONSE", {error["code"] for error in report["errors"]})

    def test_rejects_wrong_artifact_hash(self):
        def corrupt(request, *_):
            request["observation"]["artifact"]["sha256"] = "0" * 64

        report = self.validate(corrupt)

        self.assertIn("HASH_MISMATCH", {error["code"] for error in report["errors"]})

    def test_rejects_invalid_action_parameters(self):
        def change_to_scale(request, response, *_):
            response["candidates"][0].update(
                action_id="SCALE_REPLICAS",
                target={"type": "workload", "workload_id": "client"},
                parameters={"increment": 0},
            )

        report = self.validate(change_to_scale)

        self.assertIn("INVALID_PARAMETER", {error["code"] for error in report["errors"]})

    def test_malformed_nested_objects_produce_errors_instead_of_crashing(self):
        def corrupt(request, response, *_):
            request["observation"] = "invalid"
            request["experimental_constraints"] = "invalid"
            response["candidates"] = "invalid"

        report = self.validate(corrupt)

        self.assertEqual(report["status"], "FAILED")
        self.assertIn("INVALID_OBJECT", {error["code"] for error in report["errors"]})
        self.assertIn("INVALID_ARRAY", {error["code"] for error in report["errors"]})

    def assert_schema_error(self, mutator, code, path):
        report = self.validate(mutator)

        self.assertEqual(report["status"], "FAILED")
        self.assertEqual(report["stages"]["syntactic"]["status"], "FAILED")
        syntactic = {(e["code"], e["path"]) for e in report["errors"] if e["stage"] == "syntactic"}
        self.assertIn((code, path), syntactic)

    def test_schema_rejects_an_invalid_date_time(self):
        self.assert_schema_error(
            lambda request, *_: request.update(created_at="ayer"),
            "SCHEMA_FORMAT", "/request/created_at",
        )

    def test_schema_rejects_an_incomplete_mechanism(self):
        self.assert_schema_error(
            lambda request, response, *_: response.update(mechanism={}),
            "MISSING_FIELD", "/response/mechanism/mechanism_id",
        )

    def test_schema_rejects_an_unsupported_media_type(self):
        self.assert_schema_error(
            lambda request, response, *_: response["raw_response"].update(media_type="image/png"),
            "SCHEMA_ENUM", "/response/raw_response/media_type",
        )

    def test_schema_rejects_a_negative_latency(self):
        self.assert_schema_error(
            lambda request, response, *_: response["performance"].update(latency_ms=-5),
            "SCHEMA_MINIMUM", "/response/performance/latency_ms",
        )

    def test_schema_rejects_an_empty_rationale(self):
        self.assert_schema_error(
            lambda request, response, *_: response["candidates"][0].update(rationale=""),
            "SCHEMA_MIN_LENGTH", "/response/candidates/0/rationale",
        )

    def test_schema_does_not_confuse_false_with_zero(self):
        self.assert_schema_error(
            lambda request, response, *_: response.update(executed=0),
            "SCHEMA_CONST", "/response/executed",
        )

    def test_schema_hash_pattern_rejects_a_trailing_newline(self):
        def corrupt(request, response, *_):
            response["raw_response"]["sha256"] += "\n"

        self.assert_schema_error(corrupt, "SCHEMA_PATTERN", "/response/raw_response/sha256")

    def test_replay_mode_is_rejected(self):
        self.assert_schema_error(
            lambda request, *_: request["experimental_constraints"].update(mode="replay"),
            "SCHEMA_ENUM", "/request/experimental_constraints/mode",
        )

    def test_schema_conditional_rule_requires_target_for_actuation(self):
        self.assert_schema_error(
            lambda request, response, *_: response["candidates"][0].update(action_id="RESTART_WORKLOAD"),
            "INVALID_OBJECT", "/response/candidates/0/target",
        )


if __name__ == "__main__":
    unittest.main()
