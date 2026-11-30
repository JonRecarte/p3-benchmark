import json
import re
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
SCHEMA_FILE = ROOT / "contracts" / "decision-request.schema.json"


def load_schema():
    return json.loads(SCHEMA_FILE.read_text(encoding="utf-8"))


class DecisionRequestSchemaTests(unittest.TestCase):
    def test_schema_is_versioned_draft_2020_12(self):
        schema = load_schema()

        self.assertEqual(
            schema["$schema"], "https://json-schema.org/draft/2020-12/schema"
        )
        self.assertEqual(
            schema["properties"]["format_version"]["const"],
            "p3-decision-request/0.1",
        )

    def test_request_requires_common_identity_and_inputs(self):
        schema = load_schema()
        required = set(schema["required"])

        self.assertEqual(
            required,
            {
                "format_version",
                "request_id",
                "experiment_id",
                "run_id",
                "decision_id",
                "created_at",
                "observation",
                "action_catalog",
                "declarative_context",
                "allowed_context",
                "experimental_constraints",
            },
        )
        self.assertNotIn("mechanism_id", schema["properties"])

    def test_observation_is_an_immutable_artifact_reference(self):
        schema = load_schema()
        observation = schema["properties"]["observation"]
        artifact = schema["$defs"]["artifactReference"]

        self.assertIn("artifact", observation["required"])
        self.assertIn("contract", observation["required"])
        self.assertEqual(
            observation["properties"]["format_version"]["const"], "p3-xk/0.1"
        )
        self.assertEqual(set(artifact["required"]), {"path", "sha256", "media_type"})
        self.assertTrue(re.fullmatch(schema["$defs"]["sha256"]["pattern"], "a" * 64))
        self.assertIsNone(
            re.fullmatch(schema["$defs"]["sha256"]["pattern"], "not-a-hash")
        )

    def test_artifact_paths_remain_inside_the_execution_package(self):
        pattern = load_schema()["$defs"]["relativePath"]["pattern"]

        self.assertTrue(re.fullmatch(pattern, "observations/xk.json"))
        self.assertIsNone(re.fullmatch(pattern, "C:\\observations\\xk.json"))
        self.assertIsNone(re.fullmatch(pattern, "/observations/xk.json"))
        self.assertIsNone(re.fullmatch(pattern, "../outside.json"))

    def test_contract_and_catalog_versions_are_fixed(self):
        schema = load_schema()

        observation_contract = schema["properties"]["observation"]["properties"][
            "contract"
        ]
        action_catalog = schema["properties"]["action_catalog"]
        self.assertEqual(
            observation_contract["allOf"][1]["properties"]["version"]["const"],
            "p3-observation-contract/0.1",
        )
        self.assertEqual(
            action_catalog["allOf"][1]["properties"]["version"]["const"],
            "p3-action-catalog/0.1",
        )

    def test_execution_and_cluster_writes_are_always_disabled(self):
        constraints = load_schema()["properties"]["experimental_constraints"]

        self.assertFalse(constraints["properties"]["execution_allowed"]["const"])
        self.assertFalse(constraints["properties"]["cluster_write_allowed"]["const"])
        self.assertEqual(
            set(constraints["properties"]["mode"]["enum"]),
            {"read_only", "shadow"},
        )

    def test_replay_mode_is_not_part_of_p3(self):
        schema = load_schema()

        self.assertNotIn("replay", schema["properties"]["experimental_constraints"]
                         ["properties"]["mode"]["enum"])
        self.assertNotIn("replay", json.dumps(schema))

    def test_objects_are_closed_at_the_main_boundaries(self):
        schema = load_schema()

        self.assertFalse(schema["additionalProperties"])
        self.assertFalse(schema["properties"]["observation"]["additionalProperties"])
        self.assertFalse(schema["properties"]["allowed_context"]["additionalProperties"])
        self.assertFalse(
            schema["properties"]["experimental_constraints"]["additionalProperties"]
        )
        self.assertFalse(schema["$defs"]["artifactReference"]["additionalProperties"])


if __name__ == "__main__":
    unittest.main()
