import unittest
from tempfile import TemporaryDirectory

from soc_graphrag.cdm_core.mapping_engine import (
    ClassificationEngine,
    ConfigPreflight,
    RuleIndex,
)

from ._fixtures import DRAFTS, draft, envelope, write_config


class AuditSourceContextTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.preflight = ConfigPreflight()
        mapping = cls.preflight.load(DRAFTS[0], allow_draft=True)
        cls.engine = ClassificationEngine(RuleIndex([mapping]))

    def assert_unverified(self, unit):
        result = self.engine.classify(unit)
        self.assertEqual(result.status, "SOURCE_UNVERIFIED")
        self.assertIsNone(result.selected_mapping_ref)
        self.assertEqual(result.candidate_mapping_ids, ())

    def test_missing_or_null_producer(self):
        for explicit_null in (False, True):
            with self.subTest(explicit_null=explicit_null):
                unit = envelope()
                if explicit_null:
                    unit["source_context"]["producer_type"] = None
                else:
                    unit["source_context"].pop("producer_type")
                self.assert_unverified(unit)

    def test_source_type_and_collector_cannot_supply_producer(self):
        unit = envelope()
        unit["source_context"].pop("producer_type")
        unit["source_context"].update(source_type="suricata", collector_type="suricata")
        self.assert_unverified(unit)

    def test_parsed_record_cannot_supply_producer(self):
        unit = envelope(
            data={
                "event_type": "flow",
                "producer_type": "suricata",
                "program": "suricata",
            }
        )
        unit["source_context"].pop("producer_type")
        self.assert_unverified(unit)

    def test_original_event_type_is_not_inferred_from_record_or_source_type(self):
        for explicit_null in (False, True):
            with self.subTest(explicit_null=explicit_null):
                unit = envelope(
                    data={"event_type": "flow", "original_event_type": "flow"}
                )
                unit["source_context"]["source_type"] = "flow"
                if explicit_null:
                    unit["source_context"]["original_event_type"] = None
                else:
                    unit["source_context"].pop("original_event_type")
                self.assert_unverified(unit)

    def test_malformed_envelope_does_not_fall_back_to_unverified(self):
        unit = envelope()
        unit["source_context"].pop("producer_type")
        unit["provenance"]["raw_refs"] = []
        result = self.engine.classify(unit)
        self.assertEqual(result.status, "INPUT_INVALID")
        self.assertEqual(result.issues[0].location, "provenance.raw_refs")

    def test_mapping_input_without_time_context_is_not_populated_by_classifier(self):
        config = draft()
        config["match"]["when"].append(
            {"ref": "context#/trusted_time_context/year", "op": "present"}
        )
        with TemporaryDirectory() as directory:
            mapping = self.preflight.load(
                write_config(directory, config), allow_draft=True
            )
        engine = ClassificationEngine(RuleIndex([mapping]))
        unit = envelope(data={"event_type": "flow", "timestamp": "fixture-time"})
        self.assertEqual(engine.classify(unit).status, "NO_MATCH")
        self.assertNotIn("trusted_time_context", unit["source_context"])
        unit["source_context"]["trusted_time_context"] = {"year": 2026}
        self.assertEqual(engine.classify(unit).status, "CLASSIFIED")
