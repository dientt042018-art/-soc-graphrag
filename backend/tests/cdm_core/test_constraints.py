import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from soc_graphrag.cdm_core.schema_registry import SchemaRegistry
from soc_graphrag.cdm_core.schema_registry.registry import DEFAULT_SCHEMA_PATH


class ConstraintTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.registry = SchemaRegistry()

    def test_R16_class_and_object_constraints(self):
        self.assertEqual(
            self.registry.get_class_constraints(4001),
            {
                "at_least_one": ["dst_endpoint", "src_endpoint"],
            },
        )
        self.assertEqual(
            self.registry.get_object_constraints("network_endpoint"),
            {
                "at_least_one": [
                    "ip",
                    "uid",
                    "name",
                    "hostname",
                    "svc_name",
                    "instance_uid",
                    "interface_uid",
                    "interface_name",
                    "domain",
                ],
            },
        )
        self.assertEqual(self.registry.get_class_constraints(5001), {})

    def test_R17_class_associations(self):
        self.assertEqual(
            self.registry.get_associations(3002),
            {
                "actor.user": ["src_endpoint"],
                "dst_endpoint": ["user"],
                "src_endpoint": ["actor.user"],
                "user": ["dst_endpoint"],
            },
        )
        self.assertEqual(self.registry.get_associations(4001), {})

    def test_R18_local_enum_and_dictionary_fallback(self):
        direction = self.registry.get_enum(4001, "connection_info.direction_id")
        self.assertEqual(direction["1"]["caption"], "Inbound")
        device_types = self.registry.get_enum(5001, "device.type_id")
        self.assertEqual(device_types["1"]["caption"], "Server")
        self.assertEqual(self.registry.get_enum(4001, "src_endpoint.ip"), {})

        with DEFAULT_SCHEMA_PATH.open(encoding="utf-8") as source:
            fixture = json.load(source)
        local = fixture["objects"]["device"]["attributes"]["type_id"].pop("enum")
        expected = fixture["dictionary"]["attributes"]["type_id"]["enum"]
        self.assertEqual(device_types, local)
        self.assertNotEqual(device_types, expected)
        with TemporaryDirectory() as directory:
            path = Path(directory) / "schema.json"
            path.write_text(json.dumps(fixture), encoding="utf-8")
            actual = SchemaRegistry(path).get_enum(5001, "device.type_id")
        self.assertEqual(actual, expected)
