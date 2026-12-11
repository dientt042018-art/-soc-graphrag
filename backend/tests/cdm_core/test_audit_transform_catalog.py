import unittest

from soc_graphrag.cdm_core.mapping_engine.models import TransformCall
from soc_graphrag.cdm_core.mapping_engine.transform_catalog import (
    TRANSFORM_CATALOG,
    TransformSpecError,
    check_transform_chain,
)


class AuditTransformCatalogTests(unittest.TestCase):
    def check(self, name, kind, **params):
        return check_transform_chain(
            [TransformCall(name=name, params=params)], (frozenset({kind}),)
        )

    def assert_rejected(self, name, kind, code, **params):
        with self.assertRaises(TransformSpecError) as raised:
            self.check(name, kind, **params)
        self.assertEqual(raised.exception.code, code)

    def test_to_string_default_accepts_strings_only(self):
        self.assertEqual(TRANSFORM_CATALOG["to_string"].input_types, ({"string"},))
        self.assertEqual(self.check("to_string", "string").kinds, {"string"})
        for kind in ("integer", "object", "null"):
            with self.subTest(kind=kind):
                self.assert_rejected("to_string", kind, "INVALID_TRANSFORM_TYPES")

    def test_to_string_integer_requires_explicit_accept(self):
        self.assertEqual(
            self.check("to_string", "integer", accept=["integer"]).kinds, {"string"}
        )
        self.assert_rejected(
            "to_string",
            "object",
            "INVALID_TRANSFORM_TYPES",
            accept=["string", "integer"],
        )
        self.assert_rejected(
            "to_string", "null", "INVALID_TRANSFORM_TYPES", accept=["string", "integer"]
        )

    def test_to_string_non_empty_checks_known_blanks_without_trimming(self):
        to_string = TransformCall(name="to_string", params={"non_empty": True})
        for text in ("", " \t", "  valid  "):
            with self.subTest(text=text):
                lookup = TransformCall(
                    name="enum_lookup", params={"table": {"key": text}}
                )
                steps = [lookup, to_string]
                if not text or text.isspace():
                    with self.assertRaises(TransformSpecError) as raised:
                        check_transform_chain(steps, (None,))
                    self.assertEqual(raised.exception.code, "INVALID_TRANSFORM_VALUE")
                else:
                    self.assertEqual(
                        check_transform_chain(steps, (None,)).kinds, {"string"}
                    )
                self.assertEqual(lookup.params["table"]["key"], text)

    def test_to_boolean_default_accepts_native_boolean_only(self):
        self.assertEqual(TRANSFORM_CATALOG["to_boolean"].input_types, ({"boolean"},))
        self.assertEqual(self.check("to_boolean", "boolean").kinds, {"boolean"})
        for kind in ("string", "integer", "number"):
            with self.subTest(kind=kind):
                self.assert_rejected("to_boolean", kind, "INVALID_TRANSFORM_TYPES")

    def test_each_boolean_token_kind_needs_its_own_table_entries(self):
        self.assertEqual(
            self.check(
                "to_boolean", "string", true_values=["on"], false_values=["off"]
            ).kinds,
            {"boolean"},
        )
        self.assertEqual(
            self.check(
                "to_boolean", "integer", true_values=[1], false_values=[0]
            ).kinds,
            {"boolean"},
        )
        self.assert_rejected(
            "to_boolean",
            "integer",
            "INVALID_TRANSFORM_TYPES",
            true_values=["1"],
            false_values=["0"],
        )
        self.assert_rejected(
            "to_boolean",
            "integer",
            "INVALID_TRANSFORM_TYPES",
            true_values=[True],
            false_values=[False],
        )

    def test_known_boolean_tokens_outside_table_are_rejected(self):
        converter = TransformCall(
            name="to_boolean",
            params={"true_values": ["enabled"], "false_values": ["disabled"]},
        )
        for value in ("enabled", "disabled", "unexpected", " enabled "):
            with self.subTest(value=value):
                lookup = TransformCall(
                    name="enum_lookup", params={"table": {"key": value}}
                )
                if value in {"enabled", "disabled"}:
                    self.assertEqual(
                        check_transform_chain([lookup, converter], (None,)).kinds,
                        {"boolean"},
                    )
                else:
                    with self.assertRaises(TransformSpecError) as raised:
                        check_transform_chain([lookup, converter], (None,))
                    self.assertEqual(raised.exception.code, "INVALID_TRANSFORM_VALUE")

    def test_declared_sentinel_does_not_reach_boolean_token_check(self):
        calls = [
            TransformCall(
                name="enum_lookup",
                params={"table": {"key": "enabled", "other": "unset"}},
            ),
            TransformCall(
                name="sentinel_to_missing",
                params={
                    "values": ["unset"],
                    "source_scope": {"producer_type": "fixture", "field": "state"},
                },
            ),
            TransformCall(name="to_boolean", params={"true_values": ["enabled"]}),
        ]
        self.assertEqual(check_transform_chain(calls, (None,)).kinds, {"boolean"})

    def test_boolean_tables_reject_overlap_invalid_types_and_wrong_shape(self):
        for params in (
            {"true_values": ["same"], "false_values": ["same"]},
            {"true_values": [1], "false_values": [1]},
            {"true_values": [None]},
            {"true_values": [1.5]},
            {"true_values": [{"value": "on"}]},
            {"false_values": "off"},
        ):
            with self.subTest(params=params):
                self.assert_rejected(
                    "to_boolean", "boolean", "INVALID_TRANSFORM_PARAMETERS", **params
                )
