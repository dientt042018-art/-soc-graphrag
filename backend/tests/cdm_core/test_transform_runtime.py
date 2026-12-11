import unittest

from soc_graphrag.cdm_core.mapping_engine import ConfigPreflight
from soc_graphrag.cdm_core.mapping_engine.models import TransformCall
from soc_graphrag.cdm_core.mapping_engine.references import SourceReference
from soc_graphrag.cdm_core.mapping_engine.transform_catalog import TRANSFORM_CATALOG
from soc_graphrag.cdm_core.mapping_engine.transform_executor import TransformExecutor
from soc_graphrag.cdm_core.mapping_engine.transform_registry import TransformRegistry
from soc_graphrag.cdm_core.mapping_engine.transform_runtime_types import (
    NO_VALUE,
    InputState,
    TransformContext,
    TransformInput,
    TransformIssue,
    TransformResult,
    TransformStatus,
)
from soc_graphrag.cdm_core.mapping_engine.transforms import (
    INT64_MAX,
    INT64_MIN,
    identity,
)

from ._fixtures import DRAFTS
from ._transform_runtime import TransformRuntimeCase, slots


class RegistryTests(unittest.TestCase):
    def test_all_16_implementations_match_the_catalog(self):
        registry = TransformRegistry.p0()
        self.assertEqual(set(registry.ids), set(TRANSFORM_CATALOG))
        self.assertEqual(len(registry.ids), 16)
        for name in registry.ids:
            with self.subTest(name=name):
                entry = registry.lookup(name)
                self.assertTrue(callable(entry.implementation))
                self.assertEqual(entry.implementation.__name__, name)
                self.assertIs(entry.metadata, TRANSFORM_CATALOG[name])
                self.assertEqual(entry.metadata.version, "0.1.0")

    def test_duplicate_and_unknown_registration_rejected(self):
        registry = TransformRegistry.p0()
        with self.assertRaisesRegex(ValueError, "already registered"):
            registry.register("identity", identity, revision="0.1.0")
        with self.assertRaises(KeyError):
            registry.register("unknown", identity, revision="0.1.0")
        with self.assertRaises(KeyError):
            registry.lookup("unknown")

    def test_revision_signature_and_completeness_are_checked(self):
        registry = TransformRegistry()
        with self.assertRaisesRegex(ValueError, "catalog revision"):
            registry.register("identity", identity, revision="0.1.1")
        with self.assertRaisesRegex(TypeError, "accept inputs"):
            registry.register("identity", lambda inputs, params: None, revision="0.1.0")
        registry.register("identity", identity, revision="0.1.0")
        with self.assertRaisesRegex(ValueError, "Missing runtime implementations"):
            registry.require_complete()


class ExecutorTests(TransformRuntimeCase):
    def test_resolver_states_order_and_references_are_kept(self):
        record = {"null": None, "v": False, "bad": []}
        for index, (key, state) in enumerate(
            (
                ("null", InputState.NULL),
                ("v", InputState.VALUE),
                ("absent", InputState.MISSING),
                ("bad/field", InputState.INVALID),
            )
        ):
            with self.subTest(key=key):
                ref = SourceReference.parse(f"record#/{key}")
                slot = TransformInput.from_reference(
                    ref.resolve(record, {}), index, ref.text
                )
                self.assertEqual(
                    (slot.state, slot.position, slot.source_ref),
                    (state, index, ref.text),
                )
                if state in (InputState.MISSING, InputState.INVALID):
                    self.assertIs(slot.value, NO_VALUE)
                elif state is InputState.NULL:
                    self.assertIsNone(slot.value)
                else:
                    self.assertIs(slot.value, False)

    def test_empty_chain_is_identity_and_result_does_not_alias_source(self):
        source = {"value": [None, 0, False, ""]}
        result = self.executor.execute(slots(source))
        self.assert_value(result, source)
        result.value["value"].append(1)
        self.assertEqual(source, {"value": [None, 0, False, ""]})
        self.assertEqual(result.provenance[0].transform_id, "identity")

    def test_multi_step_chain_moves_one_value_and_preserves_source_trace(self):
        result = self.executor.execute(
            slots(TransformInput.missing(3), "42"),
            [
                TransformCall(name="coalesce"),
                TransformCall(name="to_integer"),
                TransformCall(name="validate_port"),
            ],
        )
        self.assert_value(result, 42)
        self.assertEqual(
            [
                (trace.transform_id, trace.step, trace.input_position, trace.source_ref)
                for trace in result.provenance
            ],
            [
                ("coalesce", 0, 1, "record#/field1"),
                ("to_integer", 1, 0, "record#/field1"),
                ("validate_port", 2, 0, "record#/field1"),
            ],
        )

    def test_chain_stops_on_missing_null_invalid_and_conflict(self):
        for values, first, expected in (
            (
                slots(TransformInput.missing()),
                TransformCall(name="identity"),
                TransformStatus.MISSING,
            ),
            (slots(None), TransformCall(name="identity"), TransformStatus.NULL),
            (slots("bad"), TransformCall(name="to_integer"), TransformStatus.INVALID),
            (
                slots(1, 2),
                TransformCall(name="coalesce", params={"mode": "require_equal"}),
                TransformStatus.CONFLICT,
            ),
        ):
            with self.subTest(status=expected):
                result = self.executor.execute(
                    values, [first, TransformCall(name="validate_port")]
                )
                self.assert_failed(result, expected)
                self.assertEqual(
                    [trace.transform_id for trace in result.provenance], [first.name]
                )

    def test_arity_and_unregistered_id_rejected(self):
        for values, chain in (
            (slots(), []),
            (slots(1, 2), []),
            (slots(1), [TransformCall(name="sum_integers")]),
            (
                slots(1),
                [TransformCall(name="identity"), TransformCall(name="coalesce")],
            ),
        ):
            with self.subTest(values=len(values), chain=chain):
                self.assert_failed(
                    self.executor.execute(values, chain),
                    TransformStatus.INVALID,
                    "INVALID_TRANSFORM_ARITY",
                )
        self.assert_failed(
            self.transform("unregistered", 1),
            TransformStatus.INVALID,
            "UNKNOWN_TRANSFORM",
        )

    def test_exception_is_sanitized_and_stops_the_chain(self):
        registry = TransformRegistry()

        def throws(inputs, params, context):
            raise RuntimeError(inputs[0].value)

        registry.register("identity", throws, revision="0.1.0")
        result = TransformExecutor(registry).execute(
            slots("sensitive-fixture"),
            [TransformCall(name="identity"), TransformCall(name="to_string")],
            context=TransformContext(rule_id="test-rule"),
        )
        self.assert_failed(result, TransformStatus.TRANSFORM_ERROR, "TRANSFORM_ERROR")
        self.assertNotIn("sensitive-fixture", repr(result))
        issue = result.issues[0]
        self.assertEqual(
            (
                issue.transform_id,
                issue.exception_type,
                issue.rule_id,
                issue.step,
                issue.source_ref,
            ),
            ("identity", "RuntimeError", "test-rule", 0, "record#/field0"),
        )
        self.assertEqual(len(result.provenance), 1)

    def test_catalog_rejects_wrong_runtime_output_type(self):
        registry = TransformRegistry()
        registry.register(
            "to_integer",
            lambda inputs, params, context: TransformResult.success(True),
            revision="0.1.0",
        )
        result = TransformExecutor(registry).execute(
            slots("1"), [TransformCall(name="to_integer")]
        )
        self.assert_failed(result, TransformStatus.TRANSFORM_ERROR, "TRANSFORM_ERROR")
        self.assertEqual(result.issues[0].exception_type, "TypeError")

    def test_callable_cannot_mutate_the_callers_json_input(self):
        registry = TransformRegistry()

        def mutating_callback(inputs, params, context):
            inputs[0].value["items"].append(2)
            return TransformResult.success(inputs[0].value)

        registry.register("identity", mutating_callback, revision="0.1.0")
        supplied = {"items": [1]}
        self.assert_value(
            TransformExecutor(registry).execute(slots(supplied)), {"items": [1, 2]}
        )
        self.assertEqual(supplied, {"items": [1]})

    def test_step_issues_and_provenance_are_accumulated(self):
        registry = TransformRegistry()
        registry.register("identity", identity, revision="0.1.0")

        def trace(inputs, params, context):
            return TransformResult(
                TransformStatus.SUCCESS,
                inputs[0].value,
                issues=(TransformIssue("TEST_NOTICE", "Execution notice"),),
            )

        registry.register("to_integer", trace, revision="0.1.0")
        result = TransformExecutor(registry).execute(
            slots(4),
            [
                TransformCall(name="to_integer"),
                TransformCall(name="identity"),
            ],
            context=TransformContext(rule_id="test-rule"),
        )
        self.assert_value(result, 4)
        self.assertEqual(
            [(issue.code, issue.step, issue.rule_id) for issue in result.issues],
            [("TEST_NOTICE", 0, "test-rule")],
        )
        self.assertEqual([trace.step for trace in result.provenance], [0, 1])

    def test_context_is_a_read_only_snapshot(self):
        metadata = {"nested": {"values": [0, False]}}
        trusted_time = {"year": 2024, "utc_offset": "+00:00"}
        context = TransformContext(
            processing_metadata=metadata, trusted_time_context=trusted_time
        )
        metadata["nested"]["values"].append(2)
        trusted_time["year"] = 2000
        self.assertEqual(context.processing_metadata["nested"]["values"], (0, False))
        self.assertEqual(context.trusted_time_context["year"], 2024)
        with self.assertRaises(TypeError):
            context.processing_metadata["nested"]["new"] = True
        with self.assertRaises(TypeError):
            context.trusted_time_context["year"] = 2000

    def test_missing_and_null_for_each_unary_transform(self):
        for name, metadata in TRANSFORM_CATALOG.items():
            if metadata.input_arity != (1, 1) or name == "sentinel_to_missing":
                continue
            params = {"table": {"a": 1}} if name == "enum_lookup" else {}
            for value, status in (
                (TransformInput.missing(), TransformStatus.MISSING),
                (None, TransformStatus.NULL),
            ):
                with self.subTest(transform=name, status=status):
                    self.assert_failed(self.transform(name, value, **params), status)

    def test_every_transform_rejects_unknown_parameter_before_execution(self):
        required = {
            "enum_lookup": {"table": {"0": 1}},
            "sentinel_to_missing": {
                "values": [0],
                "source_scope": {"producer_type": "sample", "field": "field0"},
            },
        }
        for name, metadata in TRANSFORM_CATALOG.items():
            with self.subTest(transform=name):
                result = self.transform(
                    name,
                    *([0] * metadata.input_arity[0]),
                    unsupported=True,
                    **required.get(name, {}),
                )
                self.assert_failed(
                    result, TransformStatus.INVALID, "INVALID_TRANSFORM_PARAMETERS"
                )

    def test_existing_draft_chains_can_execute_through_the_same_executor(self):
        p = ConfigPreflight()
        m1, m2, m3 = [p.load(path, allow_draft=True).config for path in DRAFTS]
        cases = (
            (
                m1.unmapped_policy.allow[0].transforms,
                slots(2**64 - 1),
                "18446744073709551615",
            ),
            (m1.field_rules[7].transforms, slots("TCP"), 6),
            (m1.field_rules[8].transforms, slots(100, 200), 300),
            (
                m2.field_rules[0].transforms,
                slots("Jan  1 00:00:00", {"year": 1970, "utc_offset": "+0000"}),
                0,
            ),
            (
                m3.field_rules[0].transforms,
                slots(TransformInput.missing(), "1970-01-01T00:00:01Z"),
                1000,
            ),
        )
        for chain, inputs, expected in cases:
            with self.subTest(chain=[call.name for call in chain]):
                self.assert_value(self.executor.execute(inputs, chain), expected)


class ScalarAndNetworkTests(TransformRuntimeCase):
    def test_identity_keeps_falsy_values_and_rejects_non_json(self):
        for value in (0, False, "", [], {}):
            with self.subTest(value=value):
                self.assert_value(self.transform("identity", value), value)
        for value in (object(), float("nan"), {1: "invalid key"}):
            with self.subTest(value=value):
                self.assert_failed(
                    self.transform("identity", value), TransformStatus.INVALID
                )

    def test_to_integer_exact_text_and_signed_bounds(self):
        for value, expected in (
            ("+0000", 0),
            ("-00001", -1),
            (str(INT64_MIN), INT64_MIN),
            (INT64_MAX, INT64_MAX),
            ("0" * 5000 + "2", 2),
        ):
            with self.subTest(expected=expected):
                self.assert_value(self.transform("to_integer", value), expected)
        for value in (
            False,
            1.0,
            " 1",
            "-",
            "0x10",
            "²",
            "9" * 50,
            INT64_MIN - 1,
            INT64_MAX + 1,
        ):
            with self.subTest(value=value):
                self.assert_failed(
                    self.transform("to_integer", value), TransformStatus.INVALID
                )
        self.assert_value(
            self.transform("to_integer", 0, min=0, max=0, accept=["integer"]), 0
        )
        self.assert_failed(
            self.transform("to_integer", "0", accept=["integer"]),
            TransformStatus.INVALID,
        )
        self.assert_failed(
            self.transform("to_integer", 0, min=2, max=1),
            TransformStatus.INVALID,
            "INVALID_TRANSFORM_PARAMETERS",
        )

    def test_to_string_only_changes_integer_when_explicitly_accepted(self):
        self.assert_value(self.transform("to_string", ""), "")
        self.assert_value(
            self.transform("to_string", "  keep  ", non_empty=True), "  keep  "
        )
        self.assert_value(self.transform("to_string", 0, accept=["integer"]), "0")
        for value in (0, False, {}, []):
            with self.subTest(value=value):
                self.assert_failed(
                    self.transform("to_string", value), TransformStatus.INVALID
                )
        self.assert_failed(
            self.transform("to_string", " \t", non_empty=True),
            TransformStatus.INVALID,
            "EMPTY_STRING",
        )
        self.assert_failed(
            self.transform("to_string", "x", non_empty=1),
            TransformStatus.INVALID,
            "INVALID_TRANSFORM_PARAMETERS",
        )

    def test_to_boolean_requires_exact_declared_tokens(self):
        self.assert_value(self.transform("to_boolean", False), False)
        self.assert_value(
            self.transform(
                "to_boolean", "yes", true_values=["yes"], false_values=["no"]
            ),
            True,
        )
        self.assert_value(self.transform("to_boolean", 0, false_values=[0]), False)
        for value in ("YES", " yes", 1, 1.0):
            with self.subTest(value=value):
                self.assert_failed(
                    self.transform("to_boolean", value, true_values=["yes"]),
                    TransformStatus.INVALID,
                )
        self.assert_failed(
            self.transform(
                "to_boolean", "yes", true_values=["yes"], false_values=["yes"]
            ),
            TransformStatus.INVALID,
            "INVALID_TRANSFORM_PARAMETERS",
        )

    def test_normalize_ip_canonicalizes_ipv4_ipv6_and_preserves_mapped_family(self):
        for value, expected in (
            ("192.0.2.1", "192.0.2.1"),
            ("2001:0DB8:0:0:0:0:0:1", "2001:db8::1"),
            ("0:0:0:0:0:ffff:192.0.2.1", "::ffff:192.0.2.1"),
            ("::", "::"),
        ):
            with self.subTest(value=value):
                self.assert_value(self.transform("normalize_ip", value), expected)
        for value in (
            "example.test",
            "192.0.2.1/24",
            "fe80::1%eth0",
            "256.0.0.1",
            1,
            "",
        ):
            with self.subTest(value=value):
                self.assert_failed(
                    self.transform("normalize_ip", value), TransformStatus.INVALID
                )

    def test_validate_port_checks_exact_integer_and_bounds(self):
        for value in (0, 1, 65535):
            with self.subTest(value=value):
                self.assert_value(self.transform("validate_port", value), value)
        for value in (-1, 65536, "443", False, 443.0):
            with self.subTest(value=value):
                self.assert_failed(
                    self.transform("validate_port", value), TransformStatus.INVALID
                )
        self.assert_failed(
            self.transform("validate_port", 0, allow_zero=False),
            TransformStatus.INVALID,
            "PORT_RANGE",
        )
        self.assert_value(self.transform("validate_port", 1, allow_zero=False), 1)
        self.assert_failed(
            self.transform("validate_port", 1, allow_zero="false"),
            TransformStatus.INVALID,
            "INVALID_TRANSFORM_PARAMETERS",
        )

    def test_normalize_mac_accepts_only_consistent_eui48(self):
        self.assert_value(
            self.transform("normalize_mac", "AA-Bb-01-00-00-00"), "aa:bb:01:00:00:00"
        )
        self.assert_value(
            self.transform("normalize_mac", "00:00:00:00:00:00"), "00:00:00:00:00:00"
        )
        for value in (
            "aa-bb:cc:dd:ee:ff",
            "aa:bb:cc:dd:ee",
            "aa:bb:cc:dd:ee:ff:00:11",
            "zz:bb:cc:dd:ee:ff",
            "",
        ):
            with self.subTest(value=value):
                self.assert_failed(
                    self.transform("normalize_mac", value),
                    TransformStatus.INVALID,
                    "INVALID_MAC",
                )
