from soc_graphrag.cdm_core.mapping_engine.models import TransformCall
from soc_graphrag.cdm_core.mapping_engine.transform_runtime_types import (
    TransformContext,
    TransformInput,
    TransformStatus,
)
from soc_graphrag.cdm_core.mapping_engine.transforms import INT64_MAX, INT64_MIN

from ._transform_runtime import TransformRuntimeCase, slots


class LookupAndMultiInputTests(TransformRuntimeCase):
    def test_enum_lookup_uses_exact_keys_and_returns_the_declared_type(self):
        for key, table, expected in (
            ("0", {"0": False}, False),
            (0, {"0": "zero"}, "zero"),
            ("TCP", {"TCP": 6}, 6),
            ("é", {"é": 1.5}, 1.5),
            ("", {"": 0}, 0),
        ):
            with self.subTest(key=key, table=table):
                self.assert_value(
                    self.transform("enum_lookup", key, table=table), expected
                )
        for key in ("tcp", " TCP", "UDP", True):
            with self.subTest(key=key):
                self.assert_failed(
                    self.transform("enum_lookup", key, table={"TCP": 6}),
                    TransformStatus.INVALID,
                )

    def test_enum_lookup_ascii_case_and_collisions(self):
        self.assert_value(
            self.transform(
                "enum_lookup", "TcP", table={"TCP": 6}, case="ascii_insensitive"
            ),
            6,
        )
        self.assert_failed(
            self.transform(
                "enum_lookup", "é", table={"a": 1}, case="ascii_insensitive"
            ),
            TransformStatus.INVALID,
            "ENUM_KEY_UNKNOWN",
        )
        for params in (
            {"table": {"TCP": 6, "tcp": 17}, "case": "ascii_insensitive"},
            {"table": {}},
            {"table": {"é": 6}, "case": "ascii_insensitive"},
            {"table": {"key": None}},
        ):
            with self.subTest(params=params):
                self.assert_failed(
                    self.transform("enum_lookup", "TCP", **params),
                    TransformStatus.INVALID,
                    "INVALID_TRANSFORM_PARAMETERS",
                )

    def test_sentinel_requires_matching_producer_field_and_optional_version(self):
        params = {
            "values": [0],
            "source_scope": {
                "producer_type": "sample",
                "source_version": "2",
                "field": "state",
            },
        }
        context = TransformContext(producer_type="sample", source_version="2")
        state = TransformInput.from_value(0, source_ref="record#/state")
        result = self.transform("sentinel_to_missing", state, context=context, **params)
        self.assert_failed(result, TransformStatus.MISSING, "SENTINEL_MISSING")
        self.assertEqual(result.provenance[0].source_ref, "record#/state")
        for slot, scoped_context in (
            (state, TransformContext(producer_type="other", source_version="2")),
            (state, TransformContext(producer_type="sample")),
            (TransformInput.from_value(0, source_ref="record#/other/state"), context),
            (TransformInput.from_value(0), context),
        ):
            with self.subTest(ref=slot.source_ref, context=scoped_context):
                self.assert_failed(
                    self.transform(
                        "sentinel_to_missing", slot, context=scoped_context, **params
                    ),
                    TransformStatus.INVALID,
                    "SENTINEL_SCOPE",
                )

    def test_sentinel_matches_null_only_if_declared_and_never_coerces_types(self):
        context = TransformContext(producer_type="sample")
        scope = {"producer_type": "sample", "field": "item#/state"}

        def run(value, sentinel):
            slot = TransformInput.from_value(value, source_ref="item#/state")
            return self.transform(
                "sentinel_to_missing",
                slot,
                context=context,
                values=[sentinel],
                source_scope=scope,
            )

        self.assert_value(run(False, 0), False)
        self.assert_value(run("", 0), "")
        self.assert_failed(run(None, 0), TransformStatus.NULL)
        self.assert_failed(run(None, None), TransformStatus.MISSING, "SENTINEL_MISSING")
        self.assert_failed(
            self.transform(
                "sentinel_to_missing",
                TransformInput.missing(),
                context=context,
                values=[0],
                source_scope=scope,
            ),
            TransformStatus.MISSING,
        )
        self.assert_failed(
            self.transform(
                "sentinel_to_missing", 0, values=[0], source_scope={"field": "state"}
            ),
            TransformStatus.INVALID,
            "INVALID_TRANSFORM_PARAMETERS",
        )

    def test_sum_integers_checks_bounds_and_overflow(self):
        self.assert_value(self.transform("sum_integers", 0, INT64_MAX), INT64_MAX)
        self.assert_value(self.transform("sum_integers", INT64_MIN, 0), INT64_MIN)
        self.assert_value(
            self.transform("sum_integers", -2, 2, 5, min_item=-2, max_item=5), 5
        )
        for values in ((INT64_MAX, 1), (INT64_MIN, -1)):
            with self.subTest(values=values):
                self.assert_failed(
                    self.transform("sum_integers", *values),
                    TransformStatus.INVALID,
                    "INTEGER_OVERFLOW",
                )
        for values in ((INT64_MAX + 1, -1), (True, 1), ("1", 1)):
            with self.subTest(values=values):
                self.assert_failed(
                    self.transform("sum_integers", *values), TransformStatus.INVALID
                )
        self.assert_failed(
            self.transform("sum_integers", 0, -1, min_item=0),
            TransformStatus.INVALID,
            "INTEGER_RANGE",
        )

    def test_sum_never_replaces_input_missing_null_or_invalid_with_zero(self):
        missing = TransformInput.missing(0, "record#/bytes")
        self.assert_failed(
            self.transform("sum_integers", missing, 1), TransformStatus.MISSING
        )
        self.assert_failed(
            self.transform("sum_integers", None, 1), TransformStatus.NULL
        )
        self.assert_failed(
            self.transform("sum_integers", None, missing), TransformStatus.MISSING
        )
        self.assert_failed(
            self.transform("sum_integers", missing, INT64_MAX + 1),
            TransformStatus.INVALID,
        )
        self.assert_failed(
            self.transform("sum_integers", None, TransformInput.invalid(1)),
            TransformStatus.INVALID,
        )

    def test_coalesce_first_available_keeps_type_order_and_selected_provenance(self):
        for expected in (0, False, "", {"nested": [False]}):
            with self.subTest(expected=expected):
                picked = TransformInput.from_value(expected, 2, "record#/candidate")
                result = self.transform(
                    "coalesce", TransformInput.missing(), picked, "fallback"
                )
                self.assert_value(result, expected)
                self.assertEqual(
                    (
                        result.provenance[0].input_position,
                        result.provenance[0].source_ref,
                    ),
                    (2, "record#/candidate"),
                )

    def test_coalesce_distinguishes_missing_and_null_with_or_without_skip(self):
        missing = TransformInput.missing()
        self.assert_failed(
            self.transform("coalesce", missing, missing), TransformStatus.MISSING
        )
        self.assert_failed(
            self.transform("coalesce", None, "fallback"), TransformStatus.NULL
        )
        self.assert_failed(
            self.transform("coalesce", missing, None, skip_null=True),
            TransformStatus.NULL,
        )
        self.assert_value(
            self.transform("coalesce", None, missing, "fallback", skip_null=True),
            "fallback",
        )
        self.assert_failed(
            self.transform("coalesce", None, None, mode="require_equal"),
            TransformStatus.NULL,
        )

    def test_coalesce_conflict_is_type_strict_including_nested_values(self):
        for left, right in (
            (False, 0),
            (1, 1.0),
            (None, ""),
            ({"v": [True]}, {"v": [1]}),
            ("1", 1),
        ):
            with self.subTest(left=left, right=right):
                self.assert_failed(
                    self.transform("coalesce", left, right, mode="require_equal"),
                    TransformStatus.CONFLICT,
                    "COALESCE_CONFLICT",
                )
        self.assert_value(
            self.transform(
                "coalesce", {"a": 1, "b": []}, {"b": [], "a": 1}, mode="require_equal"
            ),
            {"a": 1, "b": []},
        )

    def test_coalesce_does_not_hide_invalid_fallback_input(self):
        invalid = TransformInput.invalid(0, "record#/invalid-container")
        self.assert_failed(
            self.transform("coalesce", invalid, "fallback"),
            TransformStatus.INVALID,
            "INVALID_INPUT",
        )
        self.assert_failed(
            self.transform("coalesce", "fallback", invalid, mode="require_equal"),
            TransformStatus.INVALID,
            "INVALID_INPUT",
        )
        self.assert_value(self.transform("coalesce", "fallback", invalid), "fallback")
        self.assert_failed(
            self.transform("coalesce", 0, 1, mode="fallback_invalid"),
            TransformStatus.INVALID,
            "INVALID_TRANSFORM_PARAMETERS",
        )

    def test_coalesce_selected_source_ref_is_used_by_sentinel(self):
        context = TransformContext(producer_type="sample")
        chain = [
            TransformCall(name="coalesce"),
            TransformCall(
                name="sentinel_to_missing",
                params={
                    "values": ["unset"],
                    "source_scope": {
                        "producer_type": "sample",
                        "field": "record#/state",
                    },
                },
            ),
        ]
        result = self.executor.execute(
            slots(
                TransformInput.missing(0),
                TransformInput.from_value(
                    "unset",
                    1,
                    "record#/state",
                ),
            ),
            chain,
            context=context,
        )
        self.assert_failed(result, TransformStatus.MISSING, "SENTINEL_MISSING")
        self.assertEqual(
            [step.source_ref for step in result.provenance],
            ["record#/state", "record#/state"],
        )
