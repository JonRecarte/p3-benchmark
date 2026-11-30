import json
import re
import unittest
from pathlib import Path

import yaml


ROOT = Path(__file__).resolve().parents[2]
SCHEMA_FILE = ROOT / "contracts" / "decision-response.schema.json"
CATALOG_FILE = ROOT / "contracts" / "action-catalog.yaml"


def load_schema():
    return json.loads(SCHEMA_FILE.read_text(encoding="utf-8"))


def load_catalog():
    return yaml.safe_load(CATALOG_FILE.read_text(encoding="utf-8"))


class DecisionResponseSchemaTests(unittest.TestCase):
    def test_schema_is_versioned_draft_2020_12(self):
        schema = load_schema()

        self.assertEqual(
            schema["$schema"], "https://json-schema.org/draft/2020-12/schema"
        )
        self.assertEqual(
            schema["properties"]["format_version"]["const"],
            "p3-decision-response/0.1",
        )

    def test_response_links_to_request_and_decision(self):
        required = set(load_schema()["required"])

        self.assertIn("request_id", required)
        self.assertIn("decision_id", required)
        self.assertIn("mechanism", required)
        self.assertIn("candidates", required)
        self.assertIn("raw_response", required)

    def test_candidate_actions_match_catalog_exactly(self):
        schema_actions = set(
            load_schema()["$defs"]["candidate"]["properties"]["action_id"]["enum"]
        )
        catalog_actions = set(load_catalog()["actions"])

        self.assertEqual(schema_actions, catalog_actions)

    def test_candidate_keeps_rank_score_confidence_and_evidence(self):
        candidate = load_schema()["$defs"]["candidate"]

        self.assertEqual(candidate["properties"]["rank"]["minimum"], 1)
        self.assertEqual(candidate["properties"]["confidence"]["minimum"], 0)
        self.assertEqual(candidate["properties"]["confidence"]["maximum"], 1)
        self.assertEqual(candidate["properties"]["evidence"]["minItems"], 1)
        self.assertEqual(
            set(candidate["properties"]["evidence"]["items"]), {"$ref"}
        )

    def test_actuations_require_a_workload_target(self):
        candidate = load_schema()["$defs"]["candidate"]
        target_rule = candidate["allOf"][0]
        action_ids = set(
            target_rule["if"]["properties"]["action_id"]["enum"]
        )
        catalog_actuations = {
            action_id
            for action_id, action in load_catalog()["actions"].items()
            if action["kind"] == "actuation"
        }

        self.assertEqual(action_ids, catalog_actuations)
        self.assertEqual(
            target_rule["then"]["properties"]["target"]["$ref"],
            "#/$defs/target",
        )

    def test_parameter_rules_match_catalog(self):
        candidate = load_schema()["$defs"]["candidate"]
        move_rule = candidate["allOf"][1]
        scale_rule = candidate["allOf"][2]

        self.assertEqual(
            set(move_rule["if"]["properties"]["action_id"]["enum"]),
            {"MOVE_WORKLOAD", "ROLLBACK_PLACEMENT"},
        )
        self.assertEqual(
            move_rule["then"]["properties"]["parameters"]["required"],
            ["destination_cluster"],
        )
        self.assertEqual(
            scale_rule["then"]["properties"]["parameters"]["required"],
            ["increment"],
        )
        self.assertEqual(
            scale_rule["then"]["properties"]["parameters"]["properties"]
            ["increment"]["minimum"],
            1,
        )

    def test_response_can_contain_zero_or_more_candidates(self):
        candidates = load_schema()["properties"]["candidates"]

        self.assertEqual(candidates["type"], "array")
        self.assertNotIn("minItems", candidates)

    def test_unmapped_recommendations_cannot_be_executed(self):
        recommendation = load_schema()["$defs"]["unmappedRecommendation"]

        self.assertFalse(
            recommendation["properties"]["execution_supported"]["const"]
        )
        self.assertIn("original", recommendation["required"])
        self.assertIn("reason", recommendation["required"])
        self.assertIn("source", recommendation["required"])

    def test_response_never_reports_execution_or_outcome(self):
        properties = load_schema()["properties"]

        self.assertFalse(properties["executed"]["const"])
        self.assertEqual(properties["outcome"]["type"], "null")

    def test_raw_response_is_an_immutable_relative_reference(self):
        schema = load_schema()
        artifact = schema["$defs"]["artifactReference"]
        path_pattern = schema["$defs"]["relativePath"]["pattern"]

        self.assertEqual(set(artifact["required"]), {"path", "sha256", "media_type"})
        self.assertTrue(re.fullmatch(path_pattern, "raw-response/claude.md"))
        self.assertIsNone(re.fullmatch(path_pattern, "../raw-response.md"))
        self.assertTrue(
            re.fullmatch(schema["$defs"]["sha256"]["pattern"], "b" * 64)
        )

    def test_performance_supports_rules_without_tokens_or_cost(self):
        performance = load_schema()["$defs"]["performance"]

        self.assertIn({"type": "null"}, performance["properties"]["tokens"]["oneOf"])
        self.assertIn({"type": "null"}, performance["properties"]["cost"]["oneOf"])


if __name__ == "__main__":
    unittest.main()
