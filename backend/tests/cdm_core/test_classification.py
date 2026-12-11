import tempfile
import unittest

from soc_graphrag.cdm_core.mapping_engine import (
    ClassificationEngine,
    ConfigPreflight,
    ConfigurationError,
    RuleIndex,
)

from ._fixtures import DRAFTS, draft, envelope, write_config


class ClassificationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.preflight = ConfigPreflight()
        cls.mappings = [cls.preflight.load(path, allow_draft=True) for path in DRAFTS]
        cls.engine = ClassificationEngine(RuleIndex(cls.mappings))

    def test_suricata_flow_classifies_as_4001(self):
        result = self.engine.classify(envelope())
        self.assertEqual(result.status, "CLASSIFIED")
        self.assertEqual(result.selected_mapping_ref.class_uid, 4001)
        self.assertEqual(result.selected_mapping_ref.activity_id, 6)
        self.assertEqual(result.mapping_version, "0.2.0")
        self.assertEqual(result.candidate_mapping_ids, ("suricata.flow",))
        self.assertEqual(result.matched_mapping_ids, result.candidate_mapping_ids)

    def test_openssh_accepted_classifies_as_3002(self):
        result = self.engine.classify(
            envelope(
                "openssh",
                "ssh_login_accepted",
                {"program": "sshd", "result": "Accepted"},
            )
        )
        self.assertEqual(result.status, "CLASSIFIED")
        self.assertEqual(result.selected_mapping_ref.class_uid, 3002)

    def test_ansible_host_facts_classifies_as_5001(self):
        result = self.engine.classify(envelope("ansible", "host_facts_snapshot", {}))
        self.assertEqual(result.status, "CLASSIFIED")
        self.assertEqual(result.selected_mapping_ref.class_uid, 5001)
        self.assertFalse(hasattr(result, "candidate_event"))

    def test_wrong_producer_wrong_event_type_and_no_mapping(self):
        for producer, event_type in (
            ("filebeat", "flow"),
            ("suricata", "dns"),
            ("apache", "access"),
        ):
            with self.subTest(producer=producer, event_type=event_type):
                result = self.engine.classify(envelope(producer, event_type))
                self.assertEqual(result.status, "NO_MATCH")
                self.assertEqual(result.candidate_mapping_ids, ())

    def test_index_hit_but_no_matching_condition(self):
        result = self.engine.classify(envelope(data={"event_type": False}))
        self.assertEqual(result.status, "NO_MATCH")
        self.assertEqual(result.candidate_mapping_ids, ("suricata.flow",))
        self.assertEqual(result.matched_mapping_ids, ())

    def test_missing_producer_or_event_type_does_not_infer_source(self):
        for key in ("producer_type", "original_event_type"):
            with self.subTest(key=key):
                unit = envelope()
                unit["source_context"]["source_type"] = "suricata"
                del unit["source_context"][key]
                result = self.engine.classify(unit)
                self.assertEqual(result.status, "SOURCE_UNVERIFIED")
                self.assertIsNone(result.selected_mapping_ref)

    def test_invalid_envelope_is_rejected_before_classification(self):
        for section, key, bad_value in (
            ("parsed_record", "kind", "file"),
            ("parsed_record", "data", []),
            ("provenance", "raw_refs", []),
            ("provenance", "raw_refs", [False]),
            ("source_context", "producer_type", 1),
            ("source_context", "trusted_time_context", "UTC"),
            ("source_context", "trusted_time_context", {"year": "2026"}),
            (
                "source_context",
                "trusted_time_context",
                {"utc_offset": "+00:00", "iana_zone": "UTC"},
            ),
            ("source_context", "source_id", ""),
        ):
            with self.subTest(section=section, key=key, value=bad_value):
                unit = envelope()
                unit[section][key] = bad_value
                result = self.engine.classify(unit)
                self.assertEqual(result.status, "INPUT_INVALID")
                self.assertEqual(result.issues[0].code, "INVALID_ENVELOPE")
        self.assertEqual(self.engine.classify({}).status, "INPUT_INVALID")

    def test_missing_time_context_is_not_a_classification_failure(self):
        unit = envelope(
            "openssh", "ssh_login_accepted", {"program": "sshd", "result": "Accepted"}
        )
        self.assertEqual(self.engine.classify(unit).status, "CLASSIFIED")
        unit["source_context"]["trusted_time_context"] = {"year": 2026}
        self.assertEqual(self.engine.classify(unit).status, "CLASSIFIED")

    def test_invalid_condition_container_is_input_invalid(self):
        config = draft()
        config["match"]["when"] = [
            {"ref": "record#/event/type", "op": "eq", "value": "flow"}
        ]
        with tempfile.TemporaryDirectory() as directory:
            mapping = self.preflight.load(
                write_config(directory, config), allow_draft=True
            )
        engine = ClassificationEngine(RuleIndex([mapping]))
        result = engine.classify(envelope(data={"event": [{"type": "flow"}]}))
        self.assertEqual(result.status, "INPUT_INVALID")
        self.assertEqual(result.issues[0].code, "INVALID_CONTAINER")
        self.assertEqual(result.issues[0].mapping_id, "suricata.flow")

    def test_conflict_ignores_priority_and_is_deterministic(self):
        config = draft()
        config["identity"]["mapping_id"] = "alternative.flow"
        config["match"]["priority"] = 100
        with tempfile.TemporaryDirectory() as directory:
            alternative = self.preflight.load(
                write_config(directory, config), allow_draft=True
            )
        mappings = [self.mappings[0], alternative]
        first = ClassificationEngine(RuleIndex(mappings)).classify(envelope())
        second = ClassificationEngine(RuleIndex(reversed(mappings))).classify(
            envelope()
        )
        self.assertEqual(first, second)
        self.assertEqual(first.status, "RULE_CONFLICT")
        self.assertEqual(
            first.matched_mapping_ids, ("alternative.flow", "suricata.flow")
        )
        self.assertIsNone(first.selected_mapping_ref)
        self.assertIsNone(first.mapping_version)
        self.assertEqual(first.issues[0].code, "PRIORITY_POLICY_ABSENT")

    def test_draft_requires_explicit_opt_in(self):
        with self.assertRaises(ConfigurationError) as error:
            self.preflight.load(DRAFTS[0])
        self.assertEqual(error.exception.issue.code, "DRAFT_NOT_ALLOWED")
        self.assertEqual(
            self.preflight.load(DRAFTS[0], allow_draft=True).reference.class_uid, 4001
        )

    def test_explicit_approved_config_from_fixture_loads_by_default(self):
        config = draft()
        config["identity"]["state"] = "approved"
        with tempfile.TemporaryDirectory() as directory:
            mapping = self.preflight.load(write_config(directory, config))
        self.assertEqual(
            ClassificationEngine(RuleIndex([mapping])).classify(envelope()).status,
            "CLASSIFIED",
        )
