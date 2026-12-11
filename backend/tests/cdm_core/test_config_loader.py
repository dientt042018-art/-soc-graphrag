import tempfile
import unittest

import yaml

from soc_graphrag.cdm_core.mapping_engine import (
    ConfigLimits,
    ConfigurationError,
    load_config,
)

from ._fixtures import DRAFTS, draft, write_config


class ConfigLoaderTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = temp.name

    def assert_rejected(self, text, code, **options):
        with self.assertRaises(ConfigurationError) as error:
            load_config(write_config(self.directory, text), **options)
        self.assertEqual(error.exception.issue.code, code)

    def test_json_compatible_yaml(self):
        for path in DRAFTS:
            with self.subTest(path=path):
                self.assertEqual(load_config(path).identity.schema_version, "1.7.0")

    def test_utf8_block_yaml_and_scalar_types(self):
        config = draft()
        config["target"]["product"]["name"] = "Nguồn kiểm thử"
        text = yaml.safe_dump(config, sort_keys=False, allow_unicode=True)
        operand = "  - {ref: 'record#/scalar', op: in, values: [on, off, 2026-11-28, '1', 1, 1.0, true, false, null, '', 1e2, 0]}\n"
        text = text.replace("    value: flow\n", "    value: flow\n" + operand, 1)
        actual = load_config(write_config(self.directory, text))
        self.assertEqual(actual.target.product.name, "Nguồn kiểm thử")
        self.assertEqual(
            actual.match.when[1].values,
            ["on", "off", "2026-11-28", "1", 1, 1.0, True, False, None, "", 100.0, 0],
        )
        self.assertEqual(
            tuple(type(x) for x in actual.match.when[1].values),
            (str, str, str, str, int, float, bool, bool, type(None), str, float, int),
        )

    def test_invalid_yaml(self):
        self.assert_rejected("identity: [", "INVALID_YAML")

    def test_duplicate_json_and_yaml_keys(self):
        for text in ('{"one": 1, "one": 2}', "one:\n  key: 1\n  key: 2"):
            with self.subTest(text=text):
                self.assert_rejected(text, "DUPLICATE_YAML_KEY")

    def test_multiple_documents(self):
        self.assert_rejected("---\n{}\n---\n{}", "INVALID_YAML")

    def test_custom_tag(self):
        self.assert_rejected("value: !custom data", "YAML_TAG")

    def test_anchor(self):
        self.assert_rejected("value: &anchor {}", "YAML_ANCHOR")

    def test_alias(self):
        self.assert_rejected("value: *undefined", "YAML_ALIAS")

    def test_merge_key(self):
        self.assert_rejected("value: {<<: {key: 1}}", "YAML_MERGE_KEY")

    def test_unknown_keys(self):
        config = draft()
        config["target"]["product"]["unknown"] = 1
        self.assert_rejected(config, "CONFIG_STRUCTURE")

    def test_non_json_scalars(self):
        for value in (".nan", "1e999", "!!int 01", "!!bool on"):
            with self.subTest(value=value):
                self.assert_rejected(f"value: {value}", "INVALID_SCALAR")
        self.assert_rejected("value: !!timestamp 2026-11-28", "YAML_TAG")
        self.assert_rejected("1: value", "YAML_KEY_TYPE")

    def test_depth_limit(self):
        self.assert_rejected(
            "a: {b: {c: {d: 1}}}", "CONFIG_DEPTH", limits=ConfigLimits(max_depth=3)
        )

    def test_size_limit(self):
        self.assert_rejected(
            "a: " + "x" * 80, "CONFIG_SIZE", limits=ConfigLimits(max_bytes=40)
        )

    def test_rule_limit(self):
        self.assert_rejected(
            draft(), "CONFIG_RULE_LIMIT", limits=ConfigLimits(max_rules=1)
        )
