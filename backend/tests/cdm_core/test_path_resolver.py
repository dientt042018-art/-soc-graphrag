import unittest

from soc_graphrag.cdm_core.schema_registry import SchemaRegistry


class PathResolverTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.registry = SchemaRegistry()

    def test_R04_source_ip(self):
        actual = self.registry.resolve_path(4001, "src_endpoint.ip")
        self.assertEqual(
            (actual["type"], actual["requirement"]), ("ip_t", "recommended")
        )
        self.assertFalse(actual["is_object"])
        self.assertIsNone(actual["object_type"])

    def test_R05_destination_port(self):
        actual = self.registry.resolve_path(4001, "dst_endpoint.port")
        self.assertEqual(
            (actual["type"], actual["requirement"]), ("port_t", "recommended")
        )

    def test_R06_connection_direction(self):
        actual = self.registry.resolve_path(4001, "connection_info.direction_id")
        self.assertEqual(
            (actual["type"], actual["requirement"]), ("integer_t", "required")
        )

    def test_R07_device_type(self):
        actual = self.registry.resolve_path(5001, "device.type_id")
        self.assertEqual(
            (actual["type"], actual["requirement"]), ("integer_t", "required")
        )

    def test_R08_username(self):
        actual = self.registry.resolve_path(3002, "user.name")
        self.assertEqual(
            (actual["type"], actual["requirement"]), ("username_t", "recommended")
        )

    def test_R09_metadata_version(self):
        actual = self.registry.resolve_path(3002, "metadata.version")
        self.assertEqual(
            (actual["type"], actual["requirement"]), ("string_t", "required")
        )

    def test_R10_unknown_path(self):
        with self.assertRaisesRegex(
            KeyError, r"Unknown attribute 'src_endpoint\.unknown'.*UID 4001"
        ):
            self.registry.resolve_path(4001, "src_endpoint.unknown")
        with self.assertRaisesRegex(ValueError, "dot-separated schema attribute path"):
            self.registry.resolve_path(4001, "src_endpoint..ip")

    def test_R11_cannot_traverse_primitive(self):
        with self.assertRaisesRegex(
            ValueError, r"Cannot traverse 'src_endpoint\.ip'.*not an object"
        ):
            self.registry.resolve_path(4001, "src_endpoint.ip.value")

    def test_R12_nested_objects(self):
        actual = self.registry.resolve_path(3002, "actor.user")
        self.assertEqual((actual["type"], actual["object_type"]), ("object_t", "user"))
        self.assertTrue(actual["is_object"])
        leaf = self.registry.resolve_path(3002, "actor.user.name")
        self.assertEqual(leaf["type"], "username_t")
        self.assertEqual(leaf["array_paths"], [])

    def test_R13_array_object_and_scalar_leaf(self):
        array = self.registry.resolve_path(4001, "attacks")
        self.assertEqual((array["type"], array["object_type"]), ("object_t", "attack"))
        self.assertTrue(array["is_array"])
        leaf = self.registry.resolve_path(4001, "attacks.tactic.name")
        self.assertEqual(leaf["type"], "string_t")
        self.assertFalse(leaf["is_array"])
        self.assertEqual(leaf["array_paths"], ["attacks"])

    def test_R14_self_referencing_objects(self):
        cases = [
            (
                1007,
                ".".join(["process"] + ["parent_process"] * 1100 + ["name"]),
                "process_name_t",
                [],
            ),
            (3002, "src_endpoint.proxy_endpoint.proxy_endpoint.ip", "ip_t", []),
            (
                2001,
                "analytic.related_analytics.related_analytics.name",
                "string_t",
                [
                    "analytic.related_analytics",
                    "analytic.related_analytics.related_analytics",
                ],
            ),
        ]
        for uid, path, expected_type, expected_arrays in cases:
            with self.subTest(uid=uid):
                actual = self.registry.resolve_path(uid, path)
                self.assertEqual(
                    (actual["type"], actual["array_paths"]),
                    (expected_type, expected_arrays),
                )
