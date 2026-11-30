import unittest
from pathlib import Path

import yaml


ROOT = Path(__file__).resolve().parents[2]
CATALOG_FILE = ROOT / "contracts" / "action-catalog.yaml"

NON_ACTUATING = {
    "NO_ACTION",
    "WAIT_NATIVE",
    "REQUEST_OBSERVATION",
    "ABSTAIN",
    "ALERT_ONLY",
}
ACTUATING = {
    "RESTART_WORKLOAD",
    "SET_POD_LIMITS",
    "SCALE_REPLICAS",
    "MOVE_WORKLOAD",
    "ROLLBACK_PLACEMENT",
    "ISOLATE_WORKLOAD",
}


def load_catalog():
    with CATALOG_FILE.open("r", encoding="utf-8") as handle:
        return yaml.safe_load(handle)


def nested_keys(value):
    if isinstance(value, dict):
        for key, child in value.items():
            yield key
            yield from nested_keys(child)
    elif isinstance(value, list):
        for child in value:
            yield from nested_keys(child)


class ActionCatalogTests(unittest.TestCase):
    def test_catalog_contains_exactly_v1_actions(self):
        catalog = load_catalog()

        self.assertEqual(catalog["catalog_version"], "p3-action-catalog/0.1")
        self.assertEqual(set(catalog["actions"]), NON_ACTUATING | ACTUATING)

    def test_catalog_never_grants_execution_or_authorization(self):
        catalog = load_catalog()
        semantics = catalog["semantics"]

        self.assertEqual(semantics["entries_are"], "candidate_proposals")
        self.assertFalse(semantics["proposal_is_authorization"])
        self.assertFalse(semantics["proposal_is_execution"])
        self.assertFalse(semantics["initial_execution_enabled"])
        self.assertFalse(catalog["unmapped_recommendations"]["execution_supported"])

        forbidden = {"executor", "command", "authorization", "guardrails", "locks"}
        self.assertTrue(forbidden.isdisjoint(set(nested_keys(catalog))))

    def test_actuations_require_workload_and_arbitration(self):
        actions = load_catalog()["actions"]

        for action_id in ACTUATING:
            with self.subTest(action=action_id):
                action = actions[action_id]
                self.assertEqual(action["kind"], "actuation")
                self.assertEqual(action["target"], {"required": True, "type": "workload"})
                self.assertTrue(action["requires_arbitration"])

    def test_non_actuating_proposals_do_not_require_a_target(self):
        actions = load_catalog()["actions"]

        for action_id in NON_ACTUATING:
            with self.subTest(action=action_id):
                action = actions[action_id]
                self.assertEqual(action["kind"], "non_actuating")
                self.assertFalse(action["target"]["required"])
                self.assertFalse(action["requires_arbitration"])

    def test_parameters_match_p1_capabilities(self):
        actions = load_catalog()["actions"]

        self.assertEqual(
            actions["SCALE_REPLICAS"]["parameters"]["required"], ["increment"]
        )
        self.assertEqual(
            actions["SCALE_REPLICAS"]["parameters"]["properties"]["increment"]["minimum"],
            1,
        )
        for action_id in ("MOVE_WORKLOAD", "ROLLBACK_PLACEMENT"):
            self.assertEqual(
                actions[action_id]["parameters"]["required"], ["destination_cluster"]
            )

        parameterized = {"SCALE_REPLICAS", "MOVE_WORKLOAD", "ROLLBACK_PLACEMENT"}
        for action_id in (NON_ACTUATING | ACTUATING) - parameterized:
            with self.subTest(action=action_id):
                self.assertEqual(actions[action_id]["parameters"]["required"], [])
                self.assertEqual(actions[action_id]["parameters"]["properties"], {})

    def test_all_parameter_objects_are_closed(self):
        for action_id, action in load_catalog()["actions"].items():
            with self.subTest(action=action_id):
                parameters = action["parameters"]
                self.assertFalse(parameters["additional_properties"])
                self.assertEqual(set(parameters["required"]), set(parameters["properties"]))


if __name__ == "__main__":
    unittest.main()
