import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from soc_graphrag.cdm_core.schema_registry import SchemaRegistry
from soc_graphrag.cdm_core.schema_registry.registry import DEFAULT_SCHEMA_PATH


class ObservableTests(unittest.TestCase):
    def test_R19_observable_metadata_keeps_each_source(self):
        registry = SchemaRegistry()
        ip_sources = {
            "dictionary_type": {
                "schema_path": (
                    "dictionary",
                    "types",
                    "attributes",
                    "ip_t",
                    "observable",
                ),
                "value": 2,
            },
        }
        self.assertEqual(
            registry.get_observable_metadata(4001, "src_endpoint.ip"), ip_sources
        )
        self.assertEqual(
            registry.resolve_path(4001, "src_endpoint.ip")["observable_metadata"],
            ip_sources,
        )
        self.assertEqual(
            registry.get_observable_metadata(4001, "src_endpoint"),
            {
                "object": {
                    "schema_path": ("objects", "network_endpoint", "observable"),
                    "value": 20,
                },
            },
        )
        self.assertEqual(
            registry.get_observable_metadata(1007, "process.pid"),
            {
                "attribute": {
                    "schema_path": (
                        "objects",
                        "process",
                        "attributes",
                        "pid",
                        "observable",
                    ),
                    "value": 15,
                },
                "dictionary_attribute": {
                    "schema_path": ("dictionary", "attributes", "pid", "observable"),
                    "value": 15,
                },
            },
        )
        self.assertEqual(registry.get_observable_metadata(3002, "metadata.version"), {})

        with DEFAULT_SCHEMA_PATH.open(encoding="utf-8") as source:
            fixture = json.load(source)
        class_name = "win/registry_key_activity"
        fixture["classes"][class_name]["observables"] = {
            "reg_key": 900,
            "metadata.version": 901,
        }
        with TemporaryDirectory() as directory:
            path = Path(directory) / "schema.json"
            path.write_text(json.dumps(fixture), encoding="utf-8")
            actual = SchemaRegistry(path).get_observable_metadata(201001, "reg_key")
        self.assertEqual(
            actual,
            {
                "class": {
                    "schema_path": ("classes", class_name, "observables", "reg_key"),
                    "value": 900,
                },
                "object": {
                    "schema_path": ("objects", "win/reg_key", "observable"),
                    "value": 28,
                },
            },
        )
