import tempfile
import unittest

from soc_graphrag.cdm_core.mapping_engine import ConfigPreflight, ConfigurationError
from soc_graphrag.cdm_core.mapping_engine.transform_catalog import TRANSFORM_CATALOG

from ._fixtures import DRAFTS, draft, write_config


class ConfigValidatorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.preflight = ConfigPreflight()

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = temp.name

    def prepare(self, config):
        return self.preflight.load(
            write_config(self.directory, config), allow_draft=True
        )

    def assert_rejected(self, config, code):
        with self.assertRaises(ConfigurationError) as error:
            self.prepare(config)
        self.assertEqual(error.exception.issue.code, code)

    def test_three_drafts_resolve_class_activity_type_enum_and_targets(self):
        for path, triple in zip(
            DRAFTS,
            ((4001, 6, 400106), (3002, 1, 300201), (5001, 2, 500102)),
            strict=True,
        ):
            with self.subTest(path=path):
                ref = self.preflight.load(path, allow_draft=True).reference
                self.assertEqual((ref.class_uid, ref.activity_id, ref.type_uid), triple)
                self.assertEqual(len(ref.config_sha256), 64)

    def test_unknown_class_and_activity(self):
        config = draft()
        config["target"]["class_uid"] = 123456789
        self.assert_rejected(config, "UNKNOWN_CLASS")
        config = draft()
        config["target"]["activity_id"] = 123
        self.assert_rejected(config, "UNKNOWN_ACTIVITY")

    def test_unknown_target_path(self):
        config = draft()
        config["field_rules"][0]["to"] = "not_an_ocsf_field"
        self.assert_rejected(config, "UNKNOWN_TARGET_PATH")

    def test_incompatible_target_type_and_strict_enum_constant(self):
        for value, code in (
            (987, "INVALID_ENUM_VALUE"),
            (False, "TARGET_TYPE"),
            ("0", "TARGET_TYPE"),
        ):
            with self.subTest(value=value):
                config = draft()
                config["constants"][0]["value"] = value
                self.assert_rejected(config, code)

    def test_enum_lookup_values_against_attribute_enum(self):
        config = draft(2)
        config["field_rules"][5]["transforms"][0]["params"]["table"]["Linux"] = 4321
        self.assert_rejected(config, "INVALID_ENUM_VALUE")

    def test_unsupported_profile_and_inactive_dependency(self):
        config = draft()
        config["target"]["profiles"] = ["nonexistent"]
        self.assert_rejected(config, "INVALID_PROFILE")
        config = draft()
        config["constants"].append(
            {"id": "cloud", "to": "cloud.provider", "value": "test"}
        )
        self.assert_rejected(config, "INACTIVE_PROFILE")
        config["target"]["profiles"] = ["cloud"]
        self.assertEqual(self.prepare(config).reference.class_uid, 4001)

    def test_profile_required_attribute_and_object_required_are_checked(self):
        config = draft()
        config["target"]["profiles"] = ["cloud"]
        self.assert_rejected(config, "REQUIRED_TARGET_UNCOVERED")
        config = draft(2)
        config["field_rules"] = [
            rule for rule in config["field_rules"] if rule["id"] != "A6"
        ]
        self.assert_rejected(config, "REQUIRED_TARGET_UNCOVERED")

    def test_class_and_object_constraints(self):
        config = draft(1)
        config["constants"] = [
            rule for rule in config["constants"] if rule["id"] != "L-C3"
        ]
        self.assert_rejected(config, "UNSATISFIABLE_CONSTRAINT")
        config = draft()
        config["field_rules"] = [
            rule for rule in config["field_rules"] if rule["id"] != "S4"
        ]
        config["quality_policy"]["required_targets"].remove("src_endpoint.ip")
        self.assert_rejected(config, "UNSATISFIABLE_CONSTRAINT")

    def test_unknown_transform_bad_parameter_and_shape(self):
        for transforms, expected in (
            ([{"name": "unregistered"}], "UNKNOWN_TRANSFORM"),
            (
                [{"name": "normalize_ip", "params": {"unexpected": True}}],
                "INVALID_TRANSFORM_PARAMETERS",
            ),
            (
                [{"name": "validate_port", "params": {"allow_zero": 1}}],
                "INVALID_TRANSFORM_PARAMETERS",
            ),
            (
                [{"name": "iso_to_epoch_ms"}, {"name": "normalize_ip"}],
                "INVALID_TRANSFORM_TYPES",
            ),
            ([{"name": "normalize_ip"}], "TARGET_TYPE"),
        ):
            with self.subTest(transforms=transforms):
                config = draft()
                config["field_rules"][0]["transforms"] = transforms
                self.assert_rejected(config, expected)

    def test_catalog_arity_and_parameter_types(self):
        self.assertEqual(len(TRANSFORM_CATALOG), 16)
        for name, arity in {
            "sum_integers": (2, None),
            "coalesce": (2, None),
            "syslog_to_epoch_ms": (2, 2),
        }.items():
            self.assertEqual(TRANSFORM_CATALOG[name].input_arity, arity)
        self.assertEqual(
            TRANSFORM_CATALOG["syslog_to_epoch_ms"].input_types,
            ({"string"}, {"object"}),
        )
        for which, index in ((0, 8), (1, 0), (2, 0)):
            with self.subTest(which=which):
                config = draft(which)
                config["field_rules"][index]["inputs"] = ["record#/one"]
                self.assert_rejected(config, "INVALID_TRANSFORM_ARITY")

    def test_enum_lookup_rejects_invalid_tables_and_case_collisions(self):
        for params in (
            {},
            {"table": {"x": [5]}},
            {"table": {"tcp": 6, "TCP": 99}, "case": "ascii_insensitive"},
        ):
            with self.subTest(params=params):
                config = draft()
                config["field_rules"][7]["transforms"][0]["params"] = params
                self.assert_rejected(config, "INVALID_TRANSFORM_PARAMETERS")

    def test_mixed_known_outputs_must_all_fit_next_step(self):
        config = draft()
        config["field_rules"][0]["transforms"] = [
            {"name": "enum_lookup", "params": {"table": {"a": 1, "b": False}}},
            {"name": "to_integer"},
        ]
        self.assert_rejected(config, "INVALID_TRANSFORM_TYPES")

    def test_invalid_source_and_out_of_scope_item(self):
        for ref in ("record#/bad~4", "item#/ip", "event#/a"):
            with self.subTest(ref=ref):
                config = draft()
                config["field_rules"][0]["inputs"] = [ref]
                self.assert_rejected(config, "INVALID_SOURCE_REFERENCE")

    def test_valid_array_owner_and_item_reference(self):
        config = draft(2)
        config["field_rules"].append(
            {
                "id": "interfaces",
                "for_each": "record#/interfaces",
                "to": "device.network_interfaces",
                "fields": [
                    {
                        "id": "interface_ip",
                        "inputs": ["item#/ip"],
                        "to": "ip",
                        "transforms": [{"name": "normalize_ip"}],
                    }
                ],
            }
        )
        self.assertEqual(self.prepare(config).reference.class_uid, 5001)
        config["field_rules"][-1]["for_each"] = "record#"
        self.assert_rejected(config, "INVALID_ARRAY_SOURCE")
        config["field_rules"][-1]["for_each"] = "item#/interfaces"
        self.assert_rejected(config, "INVALID_SOURCE_REFERENCE")

    def test_array_leaf_without_owner_and_array_owner_conflict(self):
        config = draft(2)
        config["field_rules"].append(
            {
                "id": "interface_ip",
                "inputs": ["record#/ip"],
                "to": "device.network_interfaces.ip",
            }
        )
        self.assert_rejected(config, "INVALID_ARRAY_TARGET")
        config["field_rules"].append(
            {
                "id": "interfaces",
                "for_each": "record#/interfaces",
                "to": "device.network_interfaces",
                "fields": [{"id": "inside_ip", "inputs": ["item#/ip"], "to": "ip"}],
            }
        )
        self.assert_rejected(config, "WRITER_CONFLICT")

    def test_primitive_array_uses_item_root_and_dot_target(self):
        config = draft()
        arr = {
            "id": "labels",
            "for_each": "record#/labels",
            "to": "metadata.labels",
            "fields": [{"id": "label", "inputs": ["item#"], "to": "."}],
        }
        config["field_rules"].append(arr)
        self.prepare(config)
        arr["fields"][0]["to"] = "name"
        self.assert_rejected(config, "INVALID_ARRAY_TARGET")

    def test_just_one_with_possible_multiple_writers_requires_runtime_review(self):
        config = draft(1)
        config["target"]["class_uid"] = 3003
        config["constants"] = [
            rule for rule in config["constants"] if rule["id"] != "L-C3"
        ]
        config["field_rules"].extend(
            [
                {"id": "group", "inputs": ["record#/group"], "to": "group.name"},
                {
                    "id": "privileges",
                    "for_each": "record#/privileges",
                    "to": "privileges",
                    "fields": [{"id": "privilege", "inputs": ["item#"], "to": "."}],
                },
            ]
        )
        config["target"]["activity_id"] = int(
            next(
                key
                for key in self.preflight.registry.get_enum(3003, "activity_id")
                if key not in {"0", "99"}
            )
        )
        prepared = self.prepare(config)
        self.assertEqual(
            [issue.code for issue in prepared.warnings], ["CONDITIONAL_CONSTRAINT"]
        )

    def test_parent_child_conflict_and_conditional_conflict(self):
        for target in ("src_endpoint", "src_endpoint.ip"):
            with self.subTest(target=target):
                config = draft()
                config["field_rules"].append(
                    {
                        "id": "second",
                        "inputs": ["record#/other"],
                        "to": target,
                        "when": [{"ref": "record#/use_other", "op": "present"}],
                    }
                )
                self.assert_rejected(config, "WRITER_CONFLICT")

    def test_one_to_many_compatible_and_duplicate_targets(self):
        config = draft()
        config["field_rules"] = [
            rule for rule in config["field_rules"] if rule["id"] != "S5"
        ]
        config["field_rules"][3]["to"] = ["src_endpoint.ip", "dst_endpoint.ip"]
        self.prepare(config)
        config["field_rules"][3]["to"].append("dst_endpoint.ip")
        self.assert_rejected(config, "WRITER_CONFLICT")

    def test_reserved_writers(self):
        for target in (
            "metadata",
            "metadata.version",
            "metadata.product.uid",
            "class_uid",
            "observables",
            "unmapped.extra",
        ):
            with self.subTest(target=target):
                config = draft()
                config["constants"].append({"id": "reserved", "to": target, "value": 0})
                self.assert_rejected(config, "RESERVED_TARGET")

    def test_invalid_version_and_duplicate_rule_id(self):
        for key, value, code in (
            ("schema_version", "1.9.0", "INVALID_SCHEMA_VERSION"),
            ("mapping_version", "1.0.0-01", "INVALID_MAPPING_VERSION"),
            ("config_format_version", 2, "INVALID_FORMAT_VERSION"),
        ):
            with self.subTest(key=key):
                config = draft()
                config["identity"][key] = value
                self.assert_rejected(config, code)
        config = draft()
        config["field_rules"][0]["id"] = config["constants"][0]["id"]
        self.assert_rejected(config, "DUPLICATE_RULE_ID")

    def test_quality_target_present_in_registry_and_plan(self):
        config = draft()
        config["quality_policy"]["required_targets"] = ["start_time", "message"]
        self.assert_rejected(config, "UNWRITTEN_QUALITY_TARGET")
        config["quality_policy"]["required_targets"] = ["unknown"]
        self.assert_rejected(config, "UNKNOWN_TARGET_PATH")

    def test_unmapped_allowlist_has_unique_keys_and_scalar_values(self):
        config = draft()
        config["unmapped_policy"]["allow"].append(
            {"id": "dup-key", "from": "record#/p", "key": "suricata_flow_id"}
        )
        self.assert_rejected(config, "UNMAPPED_KEY_CONFLICT")
        config["unmapped_policy"]["allow"] = [
            {"id": "whole-record", "from": "record#", "key": "all"}
        ]
        self.assert_rejected(config, "UNMAPPED_TYPE")

    def test_priority_present_requires_an_exact_integer(self):
        for value in (None, False, "1"):
            with self.subTest(priority=value):
                config = draft()
                config["match"]["priority"] = value
                self.assert_rejected(config, "CONFIG_STRUCTURE")
