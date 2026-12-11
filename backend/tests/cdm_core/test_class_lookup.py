import json
import unittest

from soc_graphrag.cdm_core.schema_registry import SchemaRegistry
from soc_graphrag.cdm_core.schema_registry.registry import DEFAULT_SCHEMA_PATH


class ClassLookupTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.registry = SchemaRegistry()

    def test_R01_lookup_by_uid(self):
        expected = {
            3002: "authentication",
            4001: "network_activity",
            5001: "inventory_info",
        }
        actual = {uid: self.registry.get_class_by_uid(uid)["name"] for uid in expected}
        self.assertEqual(actual, expected)

    def test_R02_lookup_all_83_class_definitions_by_name_and_uid(self):
        with DEFAULT_SCHEMA_PATH.open(encoding="utf-8") as source:
            expected = json.load(source)["classes"]
        self.assertEqual(len(expected), 83)
        for name, definition in expected.items():
            with self.subTest(name=name, uid=definition["uid"]):
                self.assertEqual(self.registry.get_class_by_name(name), definition)
                self.assertEqual(
                    self.registry.get_class_by_uid(definition["uid"]), definition
                )

    def test_R20_lookup_another_class(self):
        actual = self.registry.get_class_by_name("detection_finding")
        self.assertEqual((actual["uid"], actual["name"]), (2004, "detection_finding"))
        self.assertEqual(self.registry.get_class_by_uid(2004), actual)
