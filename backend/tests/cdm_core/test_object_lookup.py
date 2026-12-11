import json
import unittest

from soc_graphrag.cdm_core.schema_registry import SchemaRegistry
from soc_graphrag.cdm_core.schema_registry.registry import DEFAULT_SCHEMA_PATH


class ObjectLookupTests(unittest.TestCase):
    def test_R03_lookup_target_objects_and_all_170_definitions(self):
        registry = SchemaRegistry()
        with DEFAULT_SCHEMA_PATH.open(encoding="utf-8") as source:
            expected = json.load(source)["objects"]
        self.assertEqual(len(expected), 170)
        for name in ("network_endpoint", "network_traffic", "device", "user"):
            self.assertIn(name, expected)
        for name, definition in expected.items():
            with self.subTest(name=name):
                self.assertEqual(registry.get_object(name), definition)
