import unittest
from hashlib import sha256
from tempfile import TemporaryDirectory

from soc_graphrag.cdm_core.mapping_engine import (
    ClassificationEngine,
    ConfigPreflight,
    ConfigurationError,
    RuleIndex,
    load_config,
)
from soc_graphrag.cdm_core.mapping_engine.models import ArrayRule

from ._fixtures import draft, envelope, write_config


class AuditPreparedMappingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.preflight = ConfigPreflight()

    def test_snapshot_keeps_all_sections_including_array_rules(self):
        config = draft()
        config["field_rules"].append(
            {
                "id": "extensions",
                "for_each": "record#/extensions",
                "to": "metadata.extensions",
                "fields": [
                    {"id": "extension-name", "inputs": ["item#/name"], "to": "name"},
                    {
                        "id": "extension-version",
                        "inputs": ["item#/version"],
                        "to": "version",
                    },
                ],
            }
        )
        with TemporaryDirectory() as directory:
            path = write_config(directory, config)
            expected = load_config(path)
            prepared = self.preflight.load(path, allow_draft=True)

        actual = prepared.config
        self.assertEqual(actual, expected)
        self.assertEqual(actual.constants, expected.constants)
        self.assertEqual(actual.field_rules, expected.field_rules)
        self.assertIsInstance(actual.field_rules[-1], ArrayRule)
        self.assertEqual(actual.field_rules[-1].fields[1].to, "version")
        self.assertEqual(actual.quality_policy, expected.quality_policy)
        self.assertEqual(actual.unmapped_policy, expected.unmapped_policy)
        self.assertEqual(actual.unmapped_policy.allow[0].from_ref, "record#/flow_id")

    def test_draft_and_approved_states_match_original_policy(self):
        for state in ("draft", "approved"):
            with self.subTest(state=state), TemporaryDirectory() as directory:
                config = draft()
                config["identity"]["state"] = state
                path = write_config(directory, config)
                if state == "draft":
                    with self.assertRaises(ConfigurationError) as raised:
                        self.preflight.load(path)
                    self.assertEqual(raised.exception.issue.code, "DRAFT_NOT_ALLOWED")
                prepared = self.preflight.load(path, allow_draft=(state == "draft"))
                self.assertEqual(prepared.state, state)
                self.assertEqual(prepared.config.identity.state, state)

    def test_input_file_and_returned_models_cannot_change_snapshot(self):
        config = draft()
        with TemporaryDirectory() as directory:
            path = write_config(directory, config)
            original_sha = sha256(path.read_bytes()).hexdigest()
            prepared = self.preflight.load(path, allow_draft=True)
            config["identity"]["mapping_version"] = "0.9.0"
            config["constants"][0]["value"] = 1
            write_config(directory, config)

        detached = prepared.config
        detached.constants[0].value = 2
        detached.field_rules[7].transforms[0].params["table"]["tcp"] = 99
        self.assertEqual(prepared.config.constants[0].value, 0)
        self.assertEqual(
            prepared.config.field_rules[7].transforms[0].params["table"]["tcp"], 6
        )
        self.assertEqual(prepared.config.identity.mapping_version, "0.2.0")
        self.assertEqual(prepared.reference.mapping_version, "0.2.0")
        self.assertEqual(prepared.reference.mapping_id, "suricata.flow")
        self.assertEqual(prepared.reference.config_sha256, original_sha)

    def test_snapshot_preserves_explicit_null_condition_operand(self):
        config = draft()
        config["match"]["when"] = [{"ref": "record#/field", "op": "eq", "value": None}]
        with TemporaryDirectory() as directory:
            prepared = self.preflight.load(
                write_config(directory, config), allow_draft=True
            )
        operand = prepared.config.match.when[0]
        self.assertIn("value", operand.model_fields_set)
        self.assertIsNone(operand.value)

    def test_classification_reference_retrieves_snapshot_by_identity_and_digest(self):
        with TemporaryDirectory() as directory:
            prepared = self.preflight.load(
                write_config(directory, draft()), allow_draft=True
            )
        index = RuleIndex([prepared])
        result = ClassificationEngine(index).classify(envelope())
        self.assertEqual(result.status, "CLASSIFIED")
        reference = result.selected_mapping_ref
        self.assertIs(index.get_prepared(reference), prepared)
        self.assertEqual(index.get_prepared(reference).config.target.class_uid, 4001)
        self.assertNotIn("config", result.model_dump())
        for changes in (
            {"config_sha256": "0" * 64},
            {"mapping_version": "0.9.0"},
            {"mapping_id": "missing"},
        ):
            with self.subTest(changes=changes):
                self.assertIsNone(
                    index.get_prepared(reference.model_copy(update=changes))
                )
