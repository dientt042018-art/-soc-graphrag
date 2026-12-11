import unittest

from soc_graphrag.cdm_core.schema_registry import SchemaRegistry


class ProfileTests(unittest.TestCase):
    def test_R15_supported_profiles_and_attribute_dependencies(self):
        registry = SchemaRegistry()
        profiles = registry.get_class_profiles(4001)
        self.assertEqual(
            profiles,
            [
                "cloud",
                "container",
                "data_classification",
                "datetime",
                "host",
                "linux/linux_users",
                "load_balancer",
                "network_proxy",
                "osint",
                "security_control",
            ],
        )
        summary = registry.get_class_requirement_summary(4001)
        self.assertEqual(
            set(summary["base"]["required"]),
            {
                "activity_id",
                "category_uid",
                "class_uid",
                "metadata",
                "severity_id",
                "time",
                "type_uid",
            },
        )
        dependent_required = {
            name: data["profiles"]
            for name, data in summary["profile_dependent"].items()
            if data["requirement"] == "required"
        }
        self.assertEqual(dependent_required, {"cloud": ["cloud"], "osint": ["osint"]})

        leaf = registry.resolve_path(4001, "attacks.tactic.name")
        self.assertEqual(leaf["profiles"], [])
        self.assertEqual(
            leaf["profile_dependencies"], {"attacks": ["security_control"]}
        )
        self.assertTrue(registry.resolve_path(4001, "metadata.profiles")["is_array"])
