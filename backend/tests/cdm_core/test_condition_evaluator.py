import unittest

from pydantic import ValidationError

from soc_graphrag.cdm_core.mapping_engine.conditions import (
    CompiledCondition,
    evaluate_conditions,
)
from soc_graphrag.cdm_core.mapping_engine.models import Condition


def evaluate(record, *specs):
    compiled = tuple(
        CompiledCondition.from_spec(Condition.model_validate(spec)) for spec in specs
    )
    return evaluate_conditions(compiled, record, {})


class ConditionEvaluatorTests(unittest.TestCase):
    def test_eq_true_false_and_strict_types(self):
        for value, operand, expected in (
            (1, 1, True),
            (1, 2, False),
            (1, "1", False),
            (True, 1, False),
            (False, 0, False),
            (1, 1.0, False),
            ("flow", "flow", True),
        ):
            with self.subTest(value=value, operand=operand):
                self.assertEqual(
                    evaluate(
                        {"v": value}, {"ref": "record#/v", "op": "eq", "value": operand}
                    ),
                    (expected, ()),
                )

    def test_in_true_and_false_with_no_coercion(self):
        spec = {"ref": "record#/v", "op": "in", "values": [1, "flow", None]}
        for value, expected in (
            (1, True),
            ("flow", True),
            ("1", False),
            (True, False),
            (None, True),
        ):
            with self.subTest(value=value):
                self.assertEqual(evaluate({"v": value}, spec), (expected, ()))

    def test_present_distinguishes_null_missing_and_falsy_values(self):
        spec = {"ref": "record#/v", "op": "present"}
        for record, expected in (
            ({}, False),
            ({"v": None}, False),
            ({"v": ""}, True),
            ({"v": 0}, True),
            ({"v": False}, True),
        ):
            with self.subTest(record=record):
                self.assertEqual(evaluate(record, spec), (expected, ()))

    def test_missing_reference_does_not_match_eq_null(self):
        spec = {"ref": "record#/v", "op": "eq", "value": None}
        self.assertEqual(evaluate({}, spec), (False, ()))
        self.assertEqual(evaluate({"v": None}, spec), (True, ()))

    def test_and_and_empty_conditions(self):
        a = {"ref": "record#/a", "op": "present"}
        b = {"ref": "record#/b", "op": "present"}
        self.assertEqual(evaluate({}), (True, ()))
        self.assertEqual(evaluate({"a": False, "b": 0}, a, b), (True, ()))
        self.assertEqual(evaluate({"a": 0}, a, b), (False, ()))

    def test_invalid_container_is_reported_even_after_a_false_condition(self):
        matched, issues = evaluate(
            {"outer": []},
            {"ref": "record#/missing", "op": "present"},
            {"ref": "record#/outer/key", "op": "present"},
        )
        self.assertFalse(matched)
        self.assertEqual(
            [(issue.code, issue.location) for issue in issues],
            [("INVALID_CONTAINER", "record#/outer/key")],
        )

    def test_invalid_operators_and_operands(self):
        for spec in (
            {"op": "eq"},
            {"op": "in", "values": None},
            {"op": "in", "values": [{}]},
            {"op": "present", "value": None},
            {"op": "regex", "value": ".*"},
        ):
            with self.subTest(spec=spec), self.assertRaises(ValidationError):
                Condition.model_validate({"ref": "record#/v", **spec})
