import unittest
from tempfile import TemporaryDirectory

from soc_graphrag.cdm_core.mapping_engine import ConfigPreflight, ConfigurationError
from soc_graphrag.cdm_core.mapping_engine.config import _check_array, load_config
from soc_graphrag.cdm_core.mapping_engine.schema_checks import SchemaChecks

from ._fixtures import draft, write_config


def add_array(config, owner, *fields):
    rule = {
        "id": "audit-array",
        "for_each": "record#/items",
        "to": owner,
        "fields": [
            {
                "id": f"item-{index}",
                "inputs": [f"item#/{path.replace('.', '/')}"],
                "to": path,
            }
            for index, path in enumerate(fields)
        ],
    }
    config["field_rules"].append(rule)
    return rule


class AuditArrayCoverageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.preflight = ConfigPreflight()

    def load(self, config):
        with TemporaryDirectory() as directory:
            return self.preflight.load(
                write_config(directory, config), allow_draft=True
            )

    def assert_rejected(self, config, code, location):
        with self.assertRaises(ConfigurationError) as raised:
            self.load(config)
        self.assertEqual(
            (raised.exception.issue.code, raised.exception.issue.location),
            (code, location),
        )

    def test_missing_extension_version_is_not_covered_by_owner_or_metadata_version(
        self,
    ):
        config = draft()
        add_array(config, "metadata.extensions", "name")
        self.assert_rejected(
            config, "REQUIRED_TARGET_UNCOVERED", "metadata.extensions.version"
        )

    def test_extension_with_version_and_name_and_item_quality_target_is_accepted(self):
        config = draft()
        add_array(config, "metadata.extensions", "name", "version")
        config["quality_policy"]["required_targets"].append(
            "metadata.extensions.version"
        )
        self.assertEqual(self.load(config).warnings, ())

    def test_extension_with_only_version_cannot_satisfy_at_least_one(self):
        config = draft()
        add_array(config, "metadata.extensions", "version")
        self.assert_rejected(config, "UNSATISFIABLE_CONSTRAINT", "metadata.extensions")

    def test_array_owner_and_item_writers_are_tracked_in_separate_scopes(self):
        config = draft()
        add_array(config, "metadata.extensions", "name", "version")
        with TemporaryDirectory() as directory:
            model = load_config(write_config(directory, config))
        checks = SchemaChecks(self.preflight.registry, model)
        owner = ("metadata", "extensions")
        _check_array(model.field_rules[-1], owner, checks)
        self.assertIn(owner, checks.planned)
        self.assertFalse(
            any(
                len(path) > len(owner) and path[: len(owner)] == owner
                for path in checks.planned
            )
        )
        self.assertEqual(
            checks.array_items[owner], {(*owner, "name"), (*owner, "version")}
        )

    def test_vulnerability_items_with_two_just_one_writers_get_a_warning(self):
        config = draft()
        config["target"].update(class_uid=2004, activity_id=1)
        config["constants"] = [config["constants"][0]]
        config["field_rules"] = [
            config["field_rules"][0],
            {"id": "finding", "inputs": ["record#/finding"], "to": "finding_info.uid"},
        ]
        config["quality_policy"]["required_targets"] = ["time", "finding_info.uid"]
        add_array(config, "vulnerabilities", "cve.uid", "cwe.uid")
        self.assertEqual(
            [
                (warning.code, warning.location)
                for warning in self.load(config).warnings
            ],
            [("CONDITIONAL_CONSTRAINT", "vulnerabilities")],
        )

    def test_nested_device_inside_auth_factor_requires_its_own_type(self):
        config = draft(1)
        rule = add_array(config, "auth_factors", "factor_type_id", "device.hostname")
        self.assert_rejected(
            config, "REQUIRED_TARGET_UNCOVERED", "auth_factors.device.type_id"
        )
        rule["fields"].append(
            {
                "id": "device-type",
                "inputs": ["item#/device/type_id"],
                "to": "device.type_id",
            }
        )
        self.assertEqual(self.load(config).warnings, ())

    def test_second_array_dimension_is_rejected(self):
        config = draft(1)
        add_array(
            config, "auth_factors", "factor_type_id", "device.network_interfaces.ip"
        )
        self.assert_rejected(config, "INVALID_ARRAY_TARGET", "item-1")
