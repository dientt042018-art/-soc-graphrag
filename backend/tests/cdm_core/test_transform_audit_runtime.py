import sys
from contextlib import contextmanager

from soc_graphrag.cdm_core.mapping_engine.models import TransformCall
from soc_graphrag.cdm_core.mapping_engine.transform_catalog import (
    TransformSpecError,
    check_transform_chain,
)
from soc_graphrag.cdm_core.mapping_engine.transform_runtime_types import TransformStatus

from ._transform_runtime import TransformRuntimeCase


class BooleanAuditFixTests(TransformRuntimeCase):
    def test_default_keeps_native_true_and_false(self):
        for value in (True, False):
            with self.subTest(value=value):
                self.assert_value(self.transform("to_boolean", value), value)

    def test_declared_boolean_tokens_can_reverse_native_values(self):
        for value, expected in ((False, True), (True, False)):
            with self.subTest(value=value):
                self.assert_value(
                    self.transform(
                        "to_boolean", value, true_values=[False], false_values=[True]
                    ),
                    expected,
                )

    def test_boolean_integer_and_string_tokens_are_distinct(self):
        for value, expected in (
            (True, True),
            (1, False),
            (False, False),
            (0, True),
            ("on", True),
            ("off", False),
        ):
            with self.subTest(value=value):
                self.assert_value(
                    self.transform(
                        "to_boolean",
                        value,
                        true_values=[True, 0, "on"],
                        false_values=[False, 1, "off"],
                    ),
                    expected,
                )

    def test_custom_table_rejects_undeclared_values_including_booleans(self):
        for value, params, code in (
            (True, {"true_values": [False]}, "UNKNOWN_BOOLEAN_TOKEN"),
            (False, {"true_values": ["on"]}, "INVALID_TRANSFORM_TYPES"),
            (False, {"true_values": [], "false_values": []}, "INVALID_TRANSFORM_TYPES"),
            ("ON", {"true_values": ["on"]}, "UNKNOWN_BOOLEAN_TOKEN"),
            (" on", {"true_values": ["on"]}, "UNKNOWN_BOOLEAN_TOKEN"),
        ):
            with self.subTest(value=value, params=params):
                self.assert_failed(
                    self.transform("to_boolean", value, **params),
                    TransformStatus.INVALID,
                    code,
                )

    def test_rejects_conflicting_or_invalid_tokens(self):
        for params in (
            {"true_values": [True], "false_values": [True]},
            {"true_values": [1.5]},
            {"false_values": "off"},
        ):
            with self.subTest(params=params):
                self.assert_failed(
                    self.transform("to_boolean", True, **params),
                    TransformStatus.INVALID,
                    "INVALID_TRANSFORM_PARAMETERS",
                )

    def test_preflight_checks_known_boolean_values_against_custom_table(self):
        lookup = TransformCall(name="enum_lookup", params={"table": {"key": True}})
        with self.assertRaises(TransformSpecError) as raised:
            check_transform_chain(
                [
                    lookup,
                    TransformCall(name="to_boolean", params={"true_values": [False]}),
                ],
                (None,),
            )
        self.assertEqual(raised.exception.code, "INVALID_TRANSFORM_VALUE")
        self.assertEqual(
            check_transform_chain(
                [
                    lookup,
                    TransformCall(name="to_boolean", params={"false_values": [True]}),
                ],
                (None,),
            ).kinds,
            {"boolean"},
        )


@contextmanager
def _python_digit_limit(limit):
    before = sys.get_int_max_str_digits()
    sys.set_int_max_str_digits(limit)
    try:
        yield
    finally:
        sys.set_int_max_str_digits(before)


def _large_integer_cases():
    for digits in (4300, 4301, 6501):
        magnitude = 10 ** (digits - 1) + 1_000_000_007
        expected = "1" + "0" * (digits - 19) + "000000001000000007"
        yield digits, magnitude, expected
        yield digits, -magnitude, "-" + expected


class IntegerDecimalAuditFixTests(TransformRuntimeCase):
    def test_to_string_and_enum_lookup_keep_ordinary_zero_negative_and_chunk_boundary(
        self,
    ):
        for number, decimal in (
            (0, "0"),
            (42, "42"),
            (-17, "-17"),
            (10**9, "1000000000"),
        ):
            with self.subTest(number=number):
                self.assert_value(
                    self.transform("to_string", number, accept=["integer"]), decimal
                )
                self.assert_value(
                    self.transform("enum_lookup", number, table={decimal: 7}), 7
                )
        self.assert_value(
            self.transform("enum_lookup", "007", table={"007": 9, "7": 7}), 9
        )

    def test_to_string_large_integer_decimal_is_exact_under_different_limits(self):
        original = sys.get_int_max_str_digits()
        for limit in (4300, 7000):
            with _python_digit_limit(limit):
                for digits, number, decimal in _large_integer_cases():
                    with self.subTest(limit=limit, digits=digits, negative=number < 0):
                        self.assert_value(
                            self.transform("to_string", number, accept=["integer"]),
                            decimal,
                        )
                        self.assertEqual(sys.get_int_max_str_digits(), limit)
        self.assertEqual(sys.get_int_max_str_digits(), original)

    def test_enum_lookup_large_integer_uses_same_exact_key_under_different_limits(self):
        original = sys.get_int_max_str_digits()
        for limit in (4300, 7000):
            with _python_digit_limit(limit):
                for digits, number, decimal in _large_integer_cases():
                    with self.subTest(limit=limit, digits=digits, negative=number < 0):
                        self.assert_value(
                            self.transform("enum_lookup", number, table={decimal: 7}), 7
                        )
                        self.assertEqual(sys.get_int_max_str_digits(), limit)
        self.assertEqual(sys.get_int_max_str_digits(), original)
