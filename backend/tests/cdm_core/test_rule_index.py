import tempfile
import unittest

from soc_graphrag.cdm_core.mapping_engine import (
    ConfigPreflight,
    ConfigurationError,
    RuleIndex,
)

from ._fixtures import DRAFTS, draft, write_config


class RuleIndexTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.preflight = ConfigPreflight()
        cls.mappings = [cls.preflight.load(path, allow_draft=True) for path in DRAFTS]

    def test_index_by_producer_and_event_type(self):
        index = RuleIndex(self.mappings)
        self.assertEqual(index.candidates("suricata", "flow"), (self.mappings[0],))
        self.assertEqual(index.candidates("suricata", "dns"), ())
        self.assertEqual(index.candidates("openssh", "flow"), ())

    def test_duplicate_id(self):
        with self.assertRaises(ConfigurationError) as error:
            RuleIndex([self.mappings[0], self.mappings[0]])
        self.assertEqual(error.exception.issue.code, "DUPLICATE_MAPPING_ID")

    def test_multiple_active_versions(self):
        config = draft()
        config["identity"]["mapping_version"] = "0.3.0"
        with tempfile.TemporaryDirectory() as directory:
            version_two = self.preflight.load(
                write_config(directory, config), allow_draft=True
            )
        with self.assertRaises(ConfigurationError) as error:
            RuleIndex([version_two, self.mappings[0]])
        self.assertEqual(error.exception.issue.code, "MULTIPLE_ACTIVE_VERSIONS")

    def test_stable_index_and_priority_warning(self):
        config = draft()
        config["identity"]["mapping_id"] = "another.flow"
        config["match"]["priority"] = 10
        with tempfile.TemporaryDirectory() as directory:
            another = self.preflight.load(
                write_config(directory, config, "zzzz.yaml"), allow_draft=True
            )
        expected = (another, self.mappings[0])
        self.assertEqual(another.warnings[0].code, "PRIORITY_POLICY_ABSENT")
        self.assertEqual(RuleIndex(expected).candidates("suricata", "flow"), expected)
        self.assertEqual(
            RuleIndex(reversed(expected)).candidates("suricata", "flow"), expected
        )
