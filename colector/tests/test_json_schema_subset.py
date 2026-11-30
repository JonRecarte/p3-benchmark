import json
import sys
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
if str(ROOT / "validation") not in sys.path:
    sys.path.insert(0, str(ROOT / "validation"))

import json_schema_subset as js


def keywords(errors):
    return [(error["keyword"], error["path"]) for error in errors]


class SupportedKeywordsTests(unittest.TestCase):
    def test_p3_schemas_only_use_supported_keywords(self):
        for name in ("decision-request.schema.json", "decision-response.schema.json"):
            with self.subTest(schema=name):
                schema = json.loads((ROOT / "contracts" / name).read_text(encoding="utf-8"))
                js.assert_supported(schema)

    def test_unsupported_keyword_fails_closed(self):
        with self.assertRaisesRegex(js.UnsupportedSchemaError, "patternProperties"):
            js.validate({}, {"type": "object", "patternProperties": {}})

    def test_unsupported_keyword_in_unreferenced_defs_fails_closed(self):
        with self.assertRaises(js.UnsupportedSchemaError):
            js.validate({}, {"$defs": {"unused": {"dependentRequired": {}}}})

    def test_non_local_ref_and_unknown_format_fail_closed(self):
        with self.assertRaises(js.UnsupportedSchemaError):
            js.validate(1, {"$ref": "https://example.invalid/schema.json"})
        with self.assertRaises(js.UnsupportedSchemaError):
            js.validate("a", {"type": "string", "format": "email"})


class AssertionTests(unittest.TestCase):
    def test_booleans_are_not_numbers(self):
        self.assertEqual(len(js.validate(0, {"const": False})), 1)
        self.assertEqual(js.validate(False, {"const": False}), [])
        self.assertEqual(js.validate(1.0, {"const": 1}), [])
        self.assertEqual(len(js.validate(True, {"type": "integer"})), 1)
        self.assertEqual(len(js.validate(True, {"enum": [1, 2]})), 1)
        self.assertEqual(js.validate(2.0, {"type": "integer"}), [])
        self.assertEqual(js.validate([1, True], {"uniqueItems": True}), [])
        self.assertEqual(len(js.validate([1, 1.0], {"uniqueItems": True})), 1)

    def test_date_time_requires_rfc3339_with_offset(self):
        schema = {"type": "string", "format": "date-time"}
        for value in ("2026-11-17T16:44:55.680+00:00", "2026-11-17T16:44:55Z",
                      "2026-11-17t16:44:55.123456789-05:30"):
            with self.subTest(valid=value):
                self.assertEqual(js.validate(value, schema), [])
        for value in ("ayer", "2026-11-17 16:44:55+00:00", "2026-11-17T16:44:55",
                      "2026-13-01T00:00:00Z", "2026-11-17", "２０２６-11-17T16:44:55Z"):
            with self.subTest(invalid=value):
                self.assertEqual(keywords(js.validate(value, schema)), [("format", "")])

    def test_pattern_is_unanchored_and_final_dollar_means_end(self):
        self.assertEqual(js.validate("zzabc", {"pattern": "abc"}), [])
        self.assertEqual(js.validate("a" * 64, {"pattern": "^[a-f0-9]{64}$"}), [])
        self.assertEqual(len(js.validate("a" * 64 + "\n", {"pattern": "^[a-f0-9]{64}$"})), 1)
        self.assertEqual(js.validate("x$", {"pattern": "^x\\$"}), [])

    def test_one_of_requires_exactly_one_alternative(self):
        schema = {"oneOf": [{"type": "number"}, {"type": "integer"}]}
        self.assertEqual(js.validate(1.5, schema), [])
        self.assertEqual(keywords(js.validate(1, schema)), [("oneOf", "")])
        self.assertEqual(keywords(js.validate("x", schema)), [("oneOf", "")])

    def test_if_then_applies_only_when_if_matches(self):
        schema = {
            "if": {"properties": {"kind": {"const": "a"}}},
            "then": {"required": ["value"]},
        }
        self.assertEqual(keywords(js.validate({"kind": "a"}, schema)), [("required", "/value")])
        self.assertEqual(js.validate({"kind": "b"}, schema), [])

    def test_errors_point_to_the_offending_member(self):
        schema = {
            "type": "object",
            "additionalProperties": False,
            "required": ["a/b"],
            "properties": {"a/b": {"type": "string"}, "list": {"items": {"minimum": 0}}},
        }
        errors = js.validate({"extra": 1, "list": [1, -1]}, schema)
        self.assertEqual(
            sorted(keywords(errors)),
            [("additionalProperties", "/extra"), ("minimum", "/list/1"), ("required", "/a~1b")],
        )

    def test_local_refs_are_resolved(self):
        schema = {
            "$defs": {"id": {"type": "string", "minLength": 1}},
            "type": "object",
            "properties": {"id": {"$ref": "#/$defs/id"}},
        }
        self.assertEqual(js.validate({"id": "x"}, schema), [])
        self.assertEqual(keywords(js.validate({"id": ""}, schema)), [("minLength", "/id")])


if __name__ == "__main__":
    unittest.main()
