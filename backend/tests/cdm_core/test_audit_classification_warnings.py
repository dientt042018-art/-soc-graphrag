import unittest
from tempfile import TemporaryDirectory

from soc_graphrag.cdm_core.mapping_engine import (
    ClassificationEngine,
    ConfigPreflight,
    RuleIndex,
)

from ._fixtures import draft, envelope, write_config


class AuditClassificationWarningTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.preflight = ConfigPreflight()

    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = directory.name

    def mapping(self, mapping_id, *, priority=None, condition=None):
        config = draft()
        config["identity"]["mapping_id"] = mapping_id
        if priority is not None:
            config["match"]["priority"] = priority
        if condition is not None:
            config["match"]["when"].append(condition)
        path = write_config(self.directory, config, f"{mapping_id}.yaml")
        return self.preflight.load(path, allow_draft=True)

    @staticmethod
    def classify(*mappings, unit=None):
        return ClassificationEngine(RuleIndex(mappings)).classify(
            envelope() if unit is None else unit
        )

    def nonmatching_mapping(self):
        return self.mapping(
            "warn.nonmatch",
            priority=7,
            condition={"ref": "record#/absent", "op": "present"},
        )

    def test_unmatched_warning_does_not_leak_to_selected_mapping(self):
        result = self.classify(self.nonmatching_mapping(), self.mapping("chosen"))
        self.assertEqual(result.status, "CLASSIFIED")
        self.assertEqual(result.matched_mapping_ids, ("chosen",))
        self.assertEqual(result.issues, ())

    def test_selected_mapping_retains_its_warning(self):
        result = self.classify(self.mapping("chosen", priority=10))
        self.assertEqual(result.status, "CLASSIFIED")
        self.assertEqual(
            [(issue.code, issue.mapping_id) for issue in result.issues],
            [("PRIORITY_POLICY_ABSENT", "chosen")],
        )

    def test_conflict_includes_warnings_only_from_matches(self):
        result = self.classify(
            self.mapping("two", priority=90),
            self.nonmatching_mapping(),
            self.mapping("one", priority=1),
        )
        self.assertEqual(result.status, "RULE_CONFLICT")
        self.assertIsNone(result.selected_mapping_ref)
        self.assertEqual(result.matched_mapping_ids, ("one", "two"))
        self.assertEqual(
            [(issue.code, issue.mapping_id) for issue in result.issues],
            [("PRIORITY_POLICY_ABSENT", "one"), ("PRIORITY_POLICY_ABSENT", "two")],
        )

    def test_no_match_discards_candidate_warnings(self):
        result = self.classify(self.nonmatching_mapping())
        self.assertEqual(result.status, "NO_MATCH")
        self.assertEqual(result.candidate_mapping_ids, ("warn.nonmatch",))
        self.assertEqual(result.issues, ())

    def test_invalid_input_keeps_condition_issue_without_any_mapping_warnings(self):
        invalid = self.mapping(
            "invalid",
            priority=1,
            condition={"ref": "record#/node/field", "op": "present"},
        )
        chosen = self.mapping("chosen", priority=2)
        result = self.classify(
            chosen, invalid, unit=envelope(data={"event_type": "flow", "node": []})
        )
        self.assertEqual(result.status, "INPUT_INVALID")
        self.assertEqual(result.matched_mapping_ids, ("chosen",))
        self.assertIsNone(result.selected_mapping_ref)
        self.assertEqual(
            [(issue.code, issue.mapping_id) for issue in result.issues],
            [("INVALID_CONTAINER", "invalid")],
        )

    def test_source_unverified_and_invalid_envelope_have_no_mapping_warnings(self):
        candidate = self.mapping("chosen", priority=1)
        unit = envelope()
        unit["source_context"].pop("producer_type")
        self.assertEqual(
            self.classify(candidate, unit=unit).status, "SOURCE_UNVERIFIED"
        )
        self.assertEqual(self.classify(candidate, unit=unit).issues, ())
        unit = envelope()
        unit["provenance"]["raw_refs"] = []
        result = self.classify(candidate, unit=unit)
        self.assertEqual(result.status, "INPUT_INVALID")
        self.assertEqual([issue.code for issue in result.issues], ["INVALID_ENVELOPE"])
