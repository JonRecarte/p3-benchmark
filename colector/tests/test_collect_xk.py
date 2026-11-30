import json
import sys
import tempfile
import unittest
from collections import Counter
from pathlib import Path
from unittest import mock

import requests


COLECTOR_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(COLECTOR_DIR))

import collect_xk as co


def observation(metric, workload_id, value, *, status="OK"):
    return {
        "metric": metric,
        "scope": "workload",
        "cluster_id": None,
        "workload_id": workload_id,
        "template": "current_cluster",
        "source": "prometheus",
        "p0_type": "string",
        "unit": "text",
        "collection": "promql_label",
        "required": True,
        "query": "test query",
        "status": status,
        "value": value if status == "OK" else None,
        "raw_value": "1" if status == "OK" else None,
        "no_data_reason": None,
        "error": None,
        "query_started_at": "2026-11-10T14:45:58.900+00:00",
        "query_finished_at": "2026-11-10T14:45:58.910+00:00",
        "query_duration_ms": 10.0,
        "evaluation_time": "2026-11-10T14:45:58.905+00:00",
        "series_count": 1 if status == "OK" else 0,
        "series": [],
        "series_truncated": False,
    }


def snapshot():
    observations = [
        observation("client_current_cluster", "client", "edge"),
        observation("target_current_cluster", "target", "fog"),
    ]
    return {
        "format_version": co.PROMETHEUS_SNAPSHOT_FORMAT_VERSION,
        "snapshot_id": "61d9133a-eec4-4e68-aed7-237ccf11b3d3",
        "collector": {
            "version": co.SOURCE_COLLECTOR_VERSION,
            "python": "3.12.0",
            "host_utc_offset": "+01:00",
        },
        "collection": {
            "mode": "once",
            "run_id": None,
            "sequence": 1,
            "period_seconds": None,
            "started_at": "2026-11-10T14:45:58.839+00:00",
            "finished_at": "2026-11-10T14:45:59.818+00:00",
            "collection_duration_seconds": 0.979,
            "prometheus_url": "http://prometheus:9090",
            "query_timeout_seconds": 5.0,
            "parallel_queries": 8,
            "evaluation_time_pinned": False,
            "precheck": {"enabled": True, "reachable": True},
            "evaluation_time_range": {
                "earliest": "2026-11-10T14:45:58.905+00:00",
                "latest": "2026-11-10T14:45:58.905+00:00",
                "spread_seconds": 0.0,
            },
        },
        "definitions": {"catalog": {"prometheus_queries": 133}},
        "interpretation_notes": ["test"],
        "status_counts": {"OK": 2},
        "observations": observations,
        "local_transformations": [
            {
                "name": "client_request_loss_rate",
                "status": "OK",
                "value": 0.0,
                "unit": "percent_0_100",
            }
        ],
    }


class DefinitionsTests(unittest.TestCase):
    def test_reused_catalog_keeps_p1_counts(self):
        definitions = co.load_definitions()

        self.assertEqual(len(definitions.expanded), 134)
        self.assertEqual(definitions.record["catalog"]["prometheus_queries"], 133)
        self.assertEqual(
            definitions.record["config_declared_version"],
            "p3-colector-xk-config/0.1",
        )


class ContractTests(unittest.TestCase):
    def test_contract_is_versioned_and_matches_xk(self):
        contract = co.load_observation_contract()

        self.assertEqual(contract["contract_version"], "p3-observation-contract/0.1")
        self.assertEqual(contract["xk_format_version"], co.XK_FORMAT_VERSION)

    def test_contract_rejects_unknown_observation_status(self):
        xk = co.build_xk(snapshot())
        xk["prometheus"]["observations"][0]["status"] = "HEALTHY"

        with self.assertRaisesRegex(co.XkValidationError, "status no permitido"):
            co.validate_xk(xk)

    def test_contract_rejects_null_value_with_ok_status(self):
        xk = co.build_xk(snapshot())
        xk["prometheus"]["observations"][0]["value"] = None

        with self.assertRaisesRegex(co.XkValidationError, "status=OK exige value no nulo"):
            co.validate_xk(xk)

    def test_contract_rejects_value_with_no_data_status(self):
        xk = co.build_xk(snapshot())
        observation = xk["prometheus"]["observations"][0]
        observation["status"] = "NO_DATA"
        observation["value"] = 0
        xk["prometheus"]["status_counts"] = {"NO_DATA": 1, "OK": 1}

        with self.assertRaisesRegex(co.XkValidationError, "status=NO_DATA exige value nulo"):
            co.validate_xk(xk)

    def test_contract_rejects_a_decision_inside_xk(self):
        xk = co.build_xk(snapshot())
        xk["decision"] = "NO_ACTION"

        with self.assertRaisesRegex(co.XkValidationError, "campo superior no permitido: decision"):
            co.validate_xk(xk)

    def test_contract_requires_series_count_when_prometheus_answered(self):
        xk = co.build_xk(snapshot())
        xk["prometheus"]["observations"][0]["series_count"] = None

        with self.assertRaisesRegex(co.XkValidationError, "status=OK exige series_count entero"):
            co.validate_xk(xk)

    def test_contract_rejects_series_count_without_query(self):
        xk = co.build_xk(snapshot())
        observation = xk["prometheus"]["observations"][0]
        observation.update(status="NOT_QUERIED", value=None, raw_value=None, series_count=1)
        xk["prometheus"]["status_counts"] = {"NOT_QUERIED": 1, "OK": 1}

        with self.assertRaisesRegex(co.XkValidationError, "status=NOT_QUERIED exige series_count nulo"):
            co.validate_xk(xk)

    def test_contract_keeps_rule_views_and_guard_derivations_out_of_xk(self):
        for name in (
            "client_current_cluster_cpu_percent",
            "client_candidate_cluster",
            "target_candidate_memory_available_mb",
            "fog_a04_metrics_available",
        ):
            with self.subTest(name=name):
                xk = co.build_xk(snapshot())
                xk["prometheus"]["derived_metrics"].append(
                    {"name": name, "status": "OK", "value": 1, "unit": "test"}
                )
                with self.assertRaisesRegex(co.XkValidationError, "derivada no permitida en X_k"):
                    co.validate_xk(xk)

    def test_contract_assigns_placement_views_to_the_rules_adapter(self):
        views = co.load_observation_contract()["mechanism_specific_views"]["rules_p1"]

        self.assertEqual(set(views["prefixes"]), {"current_cluster", "candidate"})
        self.assertIn("X_k", views["inputs"])
        # Los mismos campos que cluster_context_rows() de P0 (derived_metrics.py, f82abb9).
        self.assertEqual(
            set(views["fields"]),
            {"cluster", "cpu_percent", "memory_available_mb", "disk_usage_percent",
             "node_ready", "power_watts"},
        )

    def test_contract_rejects_topology_status_inconsistent_with_placements(self):
        xk = co.build_xk(snapshot())
        xk["topology"]["status"] = "PARTIAL"

        with self.assertRaisesRegex(co.XkValidationError, "topology.status='PARTIAL' no corresponde"):
            co.validate_xk(xk)


class XkTests(unittest.TestCase):
    def test_build_xk_preserves_prometheus_evidence(self):
        source = snapshot()

        xk = co.build_xk(source)

        self.assertEqual(xk["format_version"], "p3-xk/0.1")
        self.assertEqual(xk["xk_id"], f"xk:{source['snapshot_id']}")
        self.assertEqual(xk["prometheus"]["observations"], source["observations"])
        self.assertEqual(
            xk["prometheus"]["derived_metrics"], source["local_transformations"]
        )

    def test_build_xk_extracts_current_placements(self):
        xk = co.build_xk(snapshot())

        placements = xk["topology"]["current_placements"]
        self.assertEqual(xk["topology"]["status"], "OK")
        self.assertEqual(placements["client"]["cluster_id"], "edge")
        self.assertEqual(placements["target"]["cluster_id"], "fog")
        self.assertEqual(
            placements["client"]["evidence_metric"], "client_current_cluster"
        )

    def test_missing_sources_are_explicit(self):
        xk = co.build_xk(snapshot())

        self.assertEqual(set(xk["additional_sources"]), set(co.NOT_COLLECTED_SOURCES))
        self.assertTrue(
            all(
                source["status"] == "NOT_COLLECTED"
                for source in xk["additional_sources"].values()
            )
        )
        self.assertIn("activated_rules_and_rule_decisions", xk["excluded_from_xk"])
        self.assertIn("arbitration_internal_state", xk["excluded_from_xk"])

    def test_rejects_an_unknown_snapshot_format(self):
        source = snapshot()
        source["format_version"] = "unknown/1"

        with self.assertRaisesRegex(ValueError, "formato de snapshot no soportado"):
            co.build_xk(source)

    def test_topology_status_follows_located_workloads(self):
        source = snapshot()
        source["observations"][1] = observation(
            "target_current_cluster", "target", None, status="NO_DATA"
        )
        self.assertEqual(co.build_topology(source)["status"], "PARTIAL")

        source["observations"][0] = observation(
            "client_current_cluster", "client", None, status="NO_DATA"
        )
        self.assertEqual(co.build_topology(source)["status"], "NO_DATA")

    def test_xk_does_not_depend_on_the_normalizing_interpreter(self):
        first = co.serialize(co.build_xk(snapshot()))

        with mock.patch.object(sys, "version", "0.0.0 (interprete ficticio)"):
            second = co.serialize(co.build_xk(snapshot()))

        self.assertEqual(first, second)
        self.assertNotIn("python", co.build_xk(snapshot())["collector"])


class DegradedXkTests(unittest.TestCase):
    """Los estados que el contrato existe para representar deben producir un X_k valido."""

    PRECHECK = {"enabled": True, "query": "vector(1)", "timeout_seconds": 2, "error": None}

    def collect(self, *, reachable: bool, query_error: Exception | None = None):
        precheck = dict(self.PRECHECK, reachable=reachable)
        query = mock.Mock(side_effect=query_error or AssertionError("no debe consultarse"))
        with mock.patch.object(co, "run_precheck", return_value=precheck), \
                mock.patch.object(co, "prometheus_query", query):
            # En serie: el recuento de llamadas del mock no debe depender de los hilos.
            xk = co.collect_xk(co.load_definitions(), "http://prometheus.invalid:9090", parallel=1)
        co.validate_xk(xk)
        return xk, query

    def test_unreachable_prometheus_produces_a_valid_xk(self):
        xk, query = self.collect(reachable=False)

        prometheus = xk["prometheus"]
        query.assert_not_called()
        self.assertEqual(prometheus["status_counts"], {"NOT_QUERIED": 133})
        self.assertTrue(all(
            obs["value"] is None and obs["series_count"] is None
            for obs in prometheus["observations"]
        ))
        self.assertEqual(
            {(metric["status"], metric["value"]) for metric in prometheus["derived_metrics"]},
            {("NOT_COMPUTABLE", None)},
        )
        self.assertEqual(xk["topology"]["status"], "NO_DATA")

    def test_failed_queries_produce_a_valid_xk(self):
        xk, query = self.collect(reachable=True, query_error=requests.Timeout("simulado"))

        prometheus = xk["prometheus"]
        self.assertEqual(query.call_count, 133)
        self.assertEqual(prometheus["status_counts"], {"ERROR": 133})
        self.assertEqual({obs["error"]["kind"] for obs in prometheus["observations"]}, {"timeout"})
        self.assertTrue(all(obs["series_count"] is None for obs in prometheus["observations"]))
        self.assertEqual(xk["topology"]["status"], "NO_DATA")

    def test_missing_input_makes_the_derived_metric_not_computable(self):
        source = snapshot()
        source["observations"] += [
            observation("client_error_rate", "client", None, status="NO_DATA"),
            observation("client_timeout_rate", "client", 0.0),
        ]
        source["status_counts"] = dict(Counter(obs["status"] for obs in source["observations"]))
        source["local_transformations"] = co.build_local_transformations(
            source["observations"], co.load_definitions()
        )

        xk = co.build_xk(source)

        derived = {metric["name"]: metric for metric in xk["prometheus"]["derived_metrics"]}
        loss = derived["client_request_loss_rate"]
        self.assertEqual(loss["status"], "NOT_COMPUTABLE")
        self.assertIsNone(loss["value"])
        self.assertEqual(loss["missing_inputs"], ["client_error_rate"])


class PublishTests(unittest.TestCase):
    def test_publish_writes_xk_and_latest(self):
        xk = co.build_xk(snapshot())

        with tempfile.TemporaryDirectory() as directory:
            output_dir = Path(directory)
            path = co.publish(xk, output_dir)

            self.assertEqual(
                path.relative_to(output_dir).as_posix(),
                "xk/2026-11-10/20261110T144558.839Z_61d9133a.json",
            )
            self.assertEqual(json.loads(path.read_text(encoding="utf-8")), xk)
            self.assertEqual(
                json.loads((output_dir / "latest.json").read_text(encoding="utf-8")),
                xk,
            )


if __name__ == "__main__":
    unittest.main()
