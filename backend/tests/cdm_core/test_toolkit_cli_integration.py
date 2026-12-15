import unittest
from copy import deepcopy

from soc_graphrag.cdm_core.mapping_engine import SchemaValidationStatus as Status
from soc_graphrag.cdm_core.mapping_engine import ToolkitAdapter
from soc_graphrag.cdm_core.resources import TOOLKIT_EXECUTABLE

from ._fixtures import draft
from .test_event_builder import EventBuilderCase
from .test_mapping_runtime import facts, flow, ssh


@unittest.skipUnless(
    TOOLKIT_EXECUTABLE.is_file(), "Pinned Toolkit artifact not provisioned"
)
class ToolkitCLIIntegrationTests(EventBuilderCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.adapter = ToolkitAdapter()

    def build(self, payload, *, unit_id, prepared=None):
        payload["provenance"]["processing_unit_id"] = unit_id
        builder, mapping = self.run_mapping(payload, prepared)
        return builder.build(mapping)

    def test_m1_m2_m3_mp04_batch_and_isolated_post_enrichment_validation(self):
        m1 = self.build(flow(), unit_id="m1")
        m2 = self.build(ssh(), unit_id="m2")
        m3 = self.build(facts(), unit_id="m3")
        before = deepcopy((m1.candidate_event, m2.candidate_event, m3.candidate_event))
        results = self.adapter.validate_batch((m1, m2, m3), enrich=True)
        self.assertEqual(
            [item.provenance.processing_unit_id for item in results], ["m1", "m2", "m3"]
        )
        for original, item in zip(before, results):
            self.assertEqual(item.original_validation.status, Status.VALID)
            self.assertEqual(item.schema_validation_status, Status.VALID)
            self.assertEqual(item.enrichment.status, "ENRICHED")
            self.assertEqual(item.processing_status, "PENDING_VALIDATION")
            self.assertEqual(item.evidence_quality_status, "NOT_ASSESSED")
            self.assertEqual(
                item.final.sha256, item.validation.report_reference.input_sha256
            )
            self.assertEqual(
                {
                    key: value
                    for key, value in item.final_candidate_event.items()
                    if key != "observables"
                },
                original,
            )
        ip_paths = {
            (obs["name"], obs["type_id"])
            for obs in results[0].final_candidate_event["observables"]
        }
        self.assertTrue({("src_endpoint.ip", 2), ("dst_endpoint.ip", 2)} <= ip_paths)
        self.assertEqual(
            results[1].final_candidate_event["user"]["name"], "fixture-user"
        )
        self.assertEqual(results[1].final_candidate_event["src_endpoint"]["port"], 2222)
        self.assertEqual(results[1].final_candidate_event["status_id"], 1)
        self.assertEqual(
            results[1].final_candidate_event["metadata"]["product"]["name"],
            "OpenSSH sshd",
        )
        self.assertEqual(
            results[2].final_candidate_event["device"]["os"]["type_id"], 200
        )
        self.assertNotIn("profiles", results[2].final_candidate_event["metadata"])
        self.assertEqual(
            (m1.candidate_event, m2.candidate_event, m3.candidate_event), before
        )

    def test_missing_ssh_time_stops_before_cli_and_m3_configured_profile_validates(
        self,
    ):
        missing_time = self.build(ssh(trusted_time=False), unit_id="m2-no-time")
        config = draft(2)
        config["target"]["profiles"] = ["datetime"]
        m3 = self.build(
            facts(system="Darwin"), unit_id="m3-profile", prepared=self.prepare(config)
        )
        denied, profile = self.adapter.validate_batch((missing_time, m3))
        self.assertEqual(denied.schema_validation_status, Status.NOT_RUN)
        self.assertIsNone(denied.validation.correlation_id)
        self.assertIsNone(denied.final_candidate_event)
        self.assertEqual(denied.operational_errors[0].code, "EVENT_NOT_ELIGIBLE")
        self.assertEqual(profile.schema_validation_status, Status.VALID)
        self.assertEqual(
            profile.final_candidate_event["metadata"]["profiles"], ["datetime"]
        )
        self.assertNotIn("os", profile.final_candidate_event["device"])
