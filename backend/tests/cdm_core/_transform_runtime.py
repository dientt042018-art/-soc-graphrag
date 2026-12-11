import unittest

from soc_graphrag.cdm_core.mapping_engine.models import TransformCall
from soc_graphrag.cdm_core.mapping_engine.transform_executor import TransformExecutor
from soc_graphrag.cdm_core.mapping_engine.transform_runtime_types import (
    NO_VALUE,
    TransformInput,
    TransformStatus,
)


def slots(*values):
    return [
        value
        if isinstance(value, TransformInput)
        else TransformInput.from_value(value, index, f"record#/field{index}")
        for index, value in enumerate(values)
    ]


class TransformRuntimeCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.executor = TransformExecutor()

    def transform(self, name, *values, context=None, **params):
        return self.executor.execute(
            slots(*values), [TransformCall(name=name, params=params)], context=context
        )

    def assert_value(self, result, expected):
        self.assertIs(result.status, TransformStatus.SUCCESS, result.issues)
        self.assertIs(type(result.value), type(expected))
        self.assertEqual(result.value, expected)

    def assert_failed(self, result, status, code=None):
        self.assertIs(result.status, status, result.issues)
        self.assertIs(result.value, NO_VALUE)
        self.assertTrue(result.issues)
        if code is not None:
            self.assertEqual(result.issues[-1].code, code)
