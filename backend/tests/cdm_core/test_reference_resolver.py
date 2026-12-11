import unittest

from soc_graphrag.cdm_core.mapping_engine.references import (
    ReferenceStatus,
    SourceReference,
)


class ReferenceResolverTests(unittest.TestCase):
    def test_record_and_context_roots(self):
        record, context = {"event_type": "flow"}, {"environment_id": "fixture"}
        for ref, expected in (
            ("record#", record),
            ("context#", context),
            ("context#/environment_id", "fixture"),
        ):
            with self.subTest(ref=ref):
                actual = SourceReference.parse(ref).resolve(record, context)
                self.assertIs(actual.status, ReferenceStatus.FOUND)
                self.assertEqual(actual.value, expected)

    def test_item_root_and_relative_reference(self):
        self.assertEqual(
            SourceReference.parse("item#", allow_item=True)
            .resolve({}, {}, item=7)
            .value,
            7,
        )
        self.assertEqual(
            SourceReference.parse("item#/ip", allow_item=True)
            .resolve({}, {}, item={"ip": "fixture"})
            .value,
            "fixture",
        )
        with self.assertRaises(ValueError):
            SourceReference.parse("item#/ip")

    def test_missing_key(self):
        result = SourceReference.parse("record#/a/b").resolve({"a": {}}, {})
        self.assertIs(result.status, ReferenceStatus.MISSING)
        self.assertEqual(result.failed_segment, 1)

    def test_null_empty_zero_false_are_found(self):
        for value in (None, "", 0, False):
            with self.subTest(value=value):
                actual = SourceReference.parse("record#/value").resolve(
                    {"value": value}, {}
                )
                self.assertIs(actual.status, ReferenceStatus.FOUND)
                self.assertIs(type(actual.value), type(value))
                self.assertEqual(actual.value, value)

    def test_nested_and_literal_dot(self):
        record = {"host.name": "literal", "host": {"name": "nested"}}
        self.assertEqual(
            SourceReference.parse("record#/host.name").resolve(record, {}).value,
            "literal",
        )
        self.assertEqual(
            SourceReference.parse("record#/host/name").resolve(record, {}).value,
            "nested",
        )

    def test_escaped_slash_and_tilde(self):
        ref = SourceReference.parse("record#/a~1b/~0key/~01")
        self.assertEqual(
            ref.resolve({"a/b": {"~key": {"~1": "value"}}}, {}).value, "value"
        )

    def test_invalid_escape_and_namespace(self):
        for ref in ("record#/bad~2", "record#/bad~", "unknown#/x", "record#x"):
            with self.subTest(ref=ref), self.assertRaises(ValueError):
                SourceReference.parse(ref)

    def test_invalid_container_distinct_from_missing(self):
        ref = SourceReference.parse("record#/outer/0")
        for value in ([], [1], 3, "text", None):
            with self.subTest(value=value):
                result = ref.resolve({"outer": value}, {})
                self.assertIs(result.status, ReferenceStatus.INVALID_CONTAINER)
                self.assertEqual(result.failed_segment, 1)
        self.assertEqual(
            ref.resolve({"outer": {"0": "object key"}}, {}).value, "object key"
        )
