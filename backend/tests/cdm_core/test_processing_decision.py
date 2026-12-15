import json
import unittest
from copy import deepcopy
from dataclasses import replace
from hashlib import sha256
from unittest.mock import patch
from zoneinfo import ZoneInfo

from soc_graphrag.cdm_core.mapping_engine import (
    ClassificationEngine,
    EventBuilder,
    MappingInput,
    MappingRuntime,
    MappingStatus,
    RuleIndex,
    ToolkitAdapter,
)
from soc_graphrag.cdm_core.mapping_engine.evidence_quality import (
    P0_POLICIES,
    EvidenceInput,
    EvidenceQualityEngine,
    InputEvidenceIssue,
    SourceEvidence,
    TimeEvidence,
)
from soc_graphrag.cdm_core.mapping_engine.evidence_quality import (
    EvidenceQualityStatus as Quality,
)
from soc_graphrag.cdm_core.mapping_engine.processing_decision import (
    ProcessingDecisionEngine,
)
from soc_graphrag.cdm_core.mapping_engine.processing_decision import (
    ProcessingStatus as Decision,
)
from soc_graphrag.cdm_core.mapping_engine.toolkit_adapter import (
    EnrichmentResult,
    EventSnapshot,
    OperationalError,
    ToolkitProcessingResult,
    ValidationResult,
)
from soc_graphrag.cdm_core.mapping_engine.toolkit_reports import (
    SchemaValidationStatus as Validation,
)
from soc_graphrag.cdm_core.mapping_engine.toolkit_reports import parse_report
from soc_graphrag.cdm_core.resources import TOOLKIT_EXECUTABLE

from .test_event_builder import EventBuilderCase
from .test_mapping_runtime import facts, flow, ssh
from .test_toolkit_adapter import FakeToolkit, finding, mock_toolkit, wire


def retry_error(unit, stage="validation", *, retryable=True):
    p = unit.toolkit.provenance
    return OperationalError(
        "TOOLKIT_TIMEOUT" if retryable else "SCHEMA_HASH_MISMATCH",
        stage,
        retryable,
        "Synthetic operational issue.",
        p.processing_run_id,
        p.processing_unit_id,
        p.environment_id,
        p.source_id,
    )


def update_mapping(unit, **changes):
    return replace(
        unit, build=replace(unit.build, mapping_result=replace(unit.mapping, **changes))
    )


class EvidencePolicyUnitTests(unittest.TestCase):
    def test_default_registry_and_warning_gate_are_immutable(self):
        self.assertEqual(len(P0_POLICIES), 3)
        self.assertTrue(
            all(
                not policy.allowed_warning_codes
                and policy.version == {
                    "suricata.flow": "1.1.0", "ansible.host_facts": "1.1.1",
                    "linux_auth.ssh_login_accepted": "1.2.0",
                }[policy.mapping_id]
                for policy in P0_POLICIES.values()
            )
        )
        self.assertIn(
            "trusted_syslog_context",
            P0_POLICIES["linux_auth.ssh_login_accepted"].required_criteria,
        )
        self.assertIn(
            "snapshot_collection_time",
            P0_POLICIES["ansible.host_facts"].conditional_criteria,
        )
        policies = dict(P0_POLICIES)
        engine = EvidenceQualityEngine(policies)
        policies.clear()
        self.assertEqual(list(engine.policies), list(P0_POLICIES))
        with self.assertRaises(TypeError):
            engine.policies["unsupported"] = None

    def test_absent_upstream_results_do_not_produce_eligibility(self):
        validation = ValidationResult(Validation.NOT_RUN)
        toolkit = ToolkitProcessingResult(
            None,
            None,
            validation,
            validation,
            EnrichmentResult(False, "NOT_REQUESTED"),
            None,
            None,
            "1.7.0",
            "",
            "NOT_ASSESSED",
            "HOLD",
            (),
        )
        result = ProcessingDecisionEngine().decide(EvidenceInput(toolkit))
        self.assertEqual(
            (result.evidence_quality_status, result.processing_status),
            (Quality.NOT_ASSESSED, Decision.HOLD),
        )
        self.assertIn("VALIDATION_NOT_RUN", result.decision_reason_codes)
        self.assertFalse(
            result.eligible_for_normalized_storage
            or result.eligible_for_primary_knowledge_graph
        )


class DecisionCase(EventBuilderCase):
    def build_input(
        self, payload, *, unit_id=None, cli=None, enrich=False, fake=None, zones=None
    ):
        payload = deepcopy(payload)
        if unit_id is not None:
            payload["provenance"]["processing_unit_id"] = unit_id
        index = RuleIndex(self.prepared)
        event = MappingInput.model_validate(payload)
        classification = ClassificationEngine(index).classify(payload)
        mapping = MappingRuntime(
            index, self.preflight.registry, time_zones=zones
        ).execute(event, classification)
        built = EventBuilder(index, self.preflight.registry).build(mapping)
        if cli is None:
            with mock_toolkit(fake or FakeToolkit()) as adapter:
                toolkit = adapter.validate(built, enrich=enrich)
        else:
            toolkit = cli.validate(built, enrich=enrich)
        context = event.source_context
        time = None
        if context.trusted_time_context:
            origin = (
                "collection_system"
                if context.producer_type == "ansible"
                else "manifest"
            )
            time = TimeEvidence(
                origin, context.trusted_time_context, ("evidence:time",)
            )
        source = SourceEvidence(context, event.provenance, ("evidence:source",), time)
        return EvidenceInput(toolkit, classification, built, source)

    def decide(self, unit, expected, quality, code=None, *, engine=None):
        result = (engine or ProcessingDecisionEngine()).decide(unit)
        self.assertEqual(result.processing_status, expected, result.reasons)
        self.assertEqual(
            result.evidence_quality_status, quality, result.evidence_quality.issues
        )
        if code:
            self.assertIn(
                code, {i.code for i in (*result.reasons, *result.non_blocking_warnings)}
            )
        self.assertEqual(
            result.eligible_for_normalized_storage, expected is Decision.READY
        )
        self.assertEqual(
            result.eligible_for_primary_knowledge_graph, expected is Decision.READY
        )
        self.assertEqual(result.retryable, expected is Decision.RETRY)
        return result


class CommonEvidenceTests(DecisionCase):
    def test_complete_handoff_exposes_identity_references_and_all_five_dimensions(self):
        unit = self.build_input(flow(), unit_id="common")
        result = self.decide(unit, Decision.READY, Quality.SATISFIED)
        self.assertEqual(result.processing_unit_id, "common")
        self.assertEqual(result.processing_run_id, "fixture-run")
        self.assertEqual(result.environment_id, "fixture-environment")
        self.assertEqual(result.source_id, "fixture-source")
        self.assertEqual(result.raw_refs, ("fixture:1", {"record": "fixture:2"}))
        self.assertEqual(result.validation_payload_sha256, unit.toolkit.final.sha256)
        self.assertEqual(result.event_build_status, "BUILT")
        self.assertEqual(result.mapping_status, "MAPPED")
        self.assertEqual(result.classification_status, "CLASSIFIED")
        self.assertEqual(result.evidence_quality.policy_version, "1.1.0")
        self.assertEqual(
            {c.dimension for c in result.evidence_quality.criteria},
            set(P0_POLICIES["suricata.flow"].required_dimensions),
        )

    def test_missing_source_metadata_and_attribution_cannot_be_inferred(self):
        unit = self.build_input(flow())
        for key in (
            "environment_id",
            "source_id",
            "source_type",
            "producer_type",
            "original_event_type",
        ):
            with self.subTest(key=key):
                context = unit.source.context.model_copy(update={key: ""})
                altered = replace(unit, source=replace(unit.source, context=context))
                self.decide(
                    altered,
                    Decision.HOLD,
                    Quality.INSUFFICIENT,
                    f"{key.upper()}_MISSING",
                )
        self.decide(
            replace(unit, source=replace(unit.source, attribution_refs=())),
            Decision.HOLD,
            Quality.INSUFFICIENT,
            "SOURCE_EVIDENCE_MISSING",
        )
        self.decide(
            replace(unit, source=None),
            Decision.HOLD,
            Quality.INSUFFICIENT,
            "PROVENANCE_MISSING",
        )

    def test_missing_raw_refs_or_processing_ids_prevent_ready(self):
        unit = self.build_input(flow())
        for field, missing in (
            ("processing_run_id", ""),
            ("processing_unit_id", ""),
            ("raw_refs", ()),
        ):
            with self.subTest(field=field):
                toolkit = replace(
                    unit.toolkit,
                    provenance=replace(unit.toolkit.provenance, **{field: missing}),
                )
                self.decide(
                    replace(unit, toolkit=toolkit),
                    Decision.HOLD,
                    Quality.INSUFFICIENT,
                    f"{field.upper()}_MISSING",
                )

    def test_reference_or_digest_mismatch_is_conflict(self):
        unit = self.build_input(flow())
        for field, value, code in (
            ("mapping_version", "9.9.9", "MAPPING_REFERENCE_CONFLICT"),
            ("config_sha256", "0" * 64, "CONFIG_DIGEST_CONFLICT"),
        ):
            with self.subTest(field=field):
                altered = unit.classification.selected_mapping_ref.model_copy(
                    update={field: value}
                )
                classification = unit.classification.model_copy(
                    update={"selected_mapping_ref": altered}
                )
                self.decide(
                    replace(unit, classification=classification),
                    Decision.HOLD,
                    Quality.CONFLICT,
                    code,
                )

    def test_reports_and_exact_final_payload_are_required(self):
        unit = self.build_input(flow())
        for update, quality, code in (
            (
                {"report_reference": None},
                Quality.INSUFFICIENT,
                "REPORT_REFERENCE_MISSING",
            ),
            (
                {"payload_sha256": "0" * 64},
                Quality.CONFLICT,
                "VALIDATION_PAYLOAD_CONFLICT",
            ),
            (
                {
                    "report_reference": replace(
                        unit.toolkit.validation.report_reference, sha256="0" * 64
                    )
                },
                Quality.CONFLICT,
                "REPORT_DIGEST_CONFLICT",
            ),
        ):
            with self.subTest(code=code):
                val = replace(unit.toolkit.validation, **update)
                tk = replace(unit.toolkit, validation=val, original_validation=val)
                self.decide(replace(unit, toolkit=tk), Decision.HOLD, quality, code)

    def test_unknown_policy_never_passes(self):
        unit = self.build_input(flow())
        unknown = unit.toolkit.mapping_ref.model_copy(
            update={"mapping_id": "unknown.mapping"}
        )
        unit = update_mapping(unit, mapping_ref=unknown)
        classification = unit.classification.model_copy(
            update={"selected_mapping_ref": unknown}
        )
        build = replace(
            unit.build, provenance=replace(unit.build.provenance, mapping_ref=unknown)
        )
        toolkit = replace(
            unit.toolkit,
            provenance=replace(unit.toolkit.provenance, mapping_ref=unknown),
        )
        result = self.decide(
            replace(unit, classification=classification, build=build, toolkit=toolkit),
            Decision.HOLD,
            Quality.NOT_ASSESSED,
            "UNKNOWN_EVIDENCE_POLICY",
        )
        self.assertEqual(result.evidence_quality.policy_id, "unknown.mapping")

    def test_raw_reference_order_and_environment_conflicts_are_detected(self):
        unit = self.build_input(flow())
        refs = list(reversed(unit.source.provenance.raw_refs))
        origin = unit.source.provenance.model_copy(update={"raw_refs": refs})
        context = unit.source.context.model_copy(
            update={"environment_id": "other-environment"}
        )
        result = self.decide(
            replace(
                unit, source=replace(unit.source, provenance=origin, context=context)
            ),
            Decision.HOLD,
            Quality.CONFLICT,
            "RAW_REFS_CONFLICT",
        )
        self.assertIn(
            "PROVENANCE_ENVIRONMENT_ID_CONFLICT",
            {issue.code for issue in result.blocking_issues},
        )

    def test_actual_final_event_metadata_and_report_findings_disagreement(self):
        unit = self.build_input(flow())
        final = unit.toolkit.final_candidate_event
        final["activity_id"] += 1
        snapshot = type(unit.toolkit.final).capture(final)
        self.decide(
            replace(unit, toolkit=replace(unit.toolkit, final=snapshot)),
            Decision.HOLD,
            Quality.CONFLICT,
            "EVENT_METADATA_CONFLICT",
        )
        val = replace(unit.toolkit.validation, status=Validation.INVALID)
        self.decide(
            replace(
                unit,
                toolkit=replace(unit.toolkit, validation=val, original_validation=val),
            ),
            Decision.HOLD,
            Quality.CONFLICT,
            "REPORT_CONTENT_CONFLICT",
        )

    def test_report_source_must_belong_to_the_recorded_validation_run(self):
        unit = self.build_input(flow())
        report = unit.toolkit.validation.report_reference
        doc = json.loads(report.report_json)
        doc["event_source"] = doc["event_source"].replace(
            "unit-000000.json", "unit-000007.json"
        )
        raw = wire(doc)
        val = replace(
            unit.toolkit.validation,
            report_reference=replace(
                report, report_json=raw, sha256=sha256(raw).hexdigest()
            ),
        )
        self.decide(
            replace(
                unit,
                toolkit=replace(unit.toolkit, validation=val, original_validation=val),
            ),
            Decision.HOLD,
            Quality.CONFLICT,
            "REPORT_RUN_CONFLICT",
        )

    def test_unreadable_snapshot_stays_held_and_evidence_is_retained(self):
        unit = self.build_input(flow())
        toolkit = replace(unit.toolkit, final=EventSnapshot(b"not-json"))
        result = self.decide(
            replace(unit, toolkit=toolkit),
            Decision.HOLD,
            Quality.CONFLICT,
            "FINAL_EVENT_MISSING",
        )
        self.assertIsNone(result.final_candidate_event)
        self.assertIs(result.toolkit_result, toolkit)


class SourcePolicyTests(DecisionCase):
    def test_suricata_missing_each_required_lineage_and_optional_fields(self):
        payload = flow(proto="ICMP")
        data = payload["parsed_record"]["data"]
        del data["flow_id"]
        del data["flow"]["start"]
        unit = self.build_input(payload)
        result = self.decide(unit, Decision.READY, Quality.SATISFIED)
        self.assertNotIn("unmapped", result.final_candidate_event)
        self.assertNotIn("port", result.final_candidate_event["src_endpoint"])
        for target in ("time", "src_endpoint.ip", "dst_endpoint.ip"):
            with self.subTest(target=target):
                modified = tuple(
                    w for w in unit.mapping.staged_writes if w.target_path != target
                )
                r = self.decide(
                    update_mapping(unit, staged_writes=modified),
                    Decision.HOLD,
                    Quality.INSUFFICIENT,
                )
                self.assertTrue(
                    any(
                        c.criterion == target and c.status is Quality.INSUFFICIENT
                        for c in r.evidence_quality.criteria
                    )
                )

    def test_suricata_interval_has_conflict_precedence_over_missing_evidence(self):
        payload = flow()
        payload["parsed_record"]["data"]["flow"]["start"] = "2024-01-02T00:00:00Z"
        unit = self.build_input(payload)
        r = self.decide(
            replace(unit, source=replace(unit.source, attribution_refs=())),
            Decision.HOLD,
            Quality.CONFLICT,
            "FLOW_INTERVAL_CONFLICT",
        )
        self.assertIn(
            "SOURCE_EVIDENCE_MISSING", {issue.code for issue in r.blocking_issues}
        )

    def test_ssh_trusted_offset_and_authentication_lineage(self):
        unit = self.build_input(ssh())
        r = self.decide(unit, Decision.READY, Quality.SATISFIED)
        time = next(c for c in r.evidence_quality.criteria if c.criterion == "time")
        self.assertEqual(time.rule_ids, ("L1",))
        self.assertEqual(
            time.source_refs,
            ("record#/timestamp_text", "context#/trusted_time_context"),
        )
        for target in ("user.name", "src_endpoint.ip"):
            with self.subTest(target=target):
                trace = tuple(
                    t for t in unit.mapping.rule_trace if target not in t.targets
                )
                self.decide(
                    update_mapping(unit, rule_trace=trace),
                    Decision.HOLD,
                    Quality.INSUFFICIENT,
                    "FIELD_LINEAGE_MISSING",
                )

    def test_ssh_missing_year_zone_and_unattested_context_are_insufficient(self):
        unit = self.build_input(ssh())
        for field, code in (
            ("year", "TRUSTED_YEAR_MISSING"),
            ("utc_offset", "TRUSTED_TIMEZONE_MISSING"),
        ):
            with self.subTest(field=field):
                time = unit.source.context.trusted_time_context.model_copy(
                    update={field: None}
                )
                context = unit.source.context.model_copy(
                    update={"trusted_time_context": time}
                )
                self.decide(
                    replace(unit, source=replace(unit.source, context=context)),
                    Decision.HOLD,
                    Quality.INSUFFICIENT,
                    code,
                )
        self.decide(
            replace(unit, source=replace(unit.source, time=None)),
            Decision.HOLD,
            Quality.INSUFFICIENT,
            "UNATTESTED_SYSLOG_TIME",
        )

    def test_ssh_both_zones_and_time_attestation_disagreement_are_conflicts(self):
        unit = self.build_input(ssh())
        time = unit.source.context.trusted_time_context.model_copy(
            update={"iana_zone": "Asia/Ho_Chi_Minh"}
        )
        source = replace(
            unit.source,
            context=unit.source.context.model_copy(
                update={"trusted_time_context": time}
            ),
        )
        self.decide(
            replace(unit, source=source),
            Decision.HOLD,
            Quality.CONFLICT,
            "TIMEZONE_CONFLICT",
        )
        different = unit.source.time.context.model_copy(update={"year": 2025})
        self.decide(
            replace(
                unit,
                source=replace(
                    unit.source, time=replace(unit.source.time, context=different)
                ),
            ),
            Decision.HOLD,
            Quality.CONFLICT,
            "TIME_ATTESTATION_CONFLICT",
        )

    def test_ssh_dst_requires_upstream_fold_evidence(self):
        payload = ssh()
        payload["parsed_record"]["data"]["timestamp_text"] = "Nov  3 01:30:00"
        payload["source_context"]["trusted_time_context"] = {
            "year": 2024,
            "iana_zone": "America/New_York",
        }
        zones = {"America/New_York": ZoneInfo("America/New_York")}
        ambiguous = self.build_input(payload, zones=zones)
        self.decide(
            ambiguous, Decision.HOLD, Quality.INSUFFICIENT, "AMBIGUOUS_LOCAL_TIME"
        )
        payload["source_context"]["trusted_time_context"]["fold"] = 1
        unit = self.build_input(payload, zones=zones)
        self.decide(unit, Decision.HOLD, Quality.INSUFFICIENT, "TRUSTED_FOLD_MISSING")
        time = replace(
            unit.source.time,
            ambiguous_local_time=True,
            fold_references=("evidence:fold",),
        )
        self.decide(
            replace(unit, source=replace(unit.source, time=time)),
            Decision.READY,
            Quality.SATISFIED,
        )

    def test_ansible_fact_versus_collection_time_uses_coalesce_lineage(self):
        direct = self.build_input(facts())
        fallback = self.build_input(facts(fact_time=False))
        for unit, expected in (
            (direct, "record#/date_time/iso8601"),
            (fallback, "context#/trusted_time_context/snapshot_time_iso8601"),
        ):
            with self.subTest(expected=expected):
                r = self.decide(unit, Decision.READY, Quality.SATISFIED)
                work = next(
                    c for c in r.evidence_quality.criteria if c.criterion == "time"
                )
                self.assertEqual(work.source_refs, (expected,))
        time = replace(fallback.source.time, origin="adapter")
        self.decide(
            replace(fallback, source=replace(fallback.source, time=time)),
            Decision.HOLD,
            Quality.INSUFFICIENT,
            "UNATTESTED_SNAPSHOT",
        )

    def test_ansible_non_linux_optional_network_identity_and_missing_hostname(self):
        payload = facts(fact_time=False, system="Darwin")
        payload["parsed_record"]["data"].pop("default_ipv4")
        unit = self.build_input(payload)
        r = self.decide(unit, Decision.READY, Quality.SATISFIED)
        self.assertNotIn("os", r.final_candidate_event["device"])
        self.assertNotIn("ip", r.final_candidate_event["device"])
        self.assertNotIn("mac", r.final_candidate_event["device"])
        self.decide(
            update_mapping(
                unit,
                rule_trace=tuple(
                    t for t in unit.mapping.rule_trace if t.rule_id != "A2"
                ),
            ),
            Decision.HOLD,
            Quality.INSUFFICIENT,
            "FIELD_LINEAGE_MISSING",
        )
        payload["source_context"].pop("trusted_time_context")
        self.decide(
            self.build_input(payload),
            Decision.HOLD,
            Quality.INSUFFICIENT,
            "FIELD_LINEAGE_MISSING",
        )

    def test_ansible_adapter_alias_conflict_and_inconsistent_source_hold(self):
        unit = self.build_input(facts())
        conflict = InputEvidenceIssue(
            "ANSIBLE_FACT_ALIAS_CONFLICT", "CONFLICT", ("evidence:alias",)
        )
        source = replace(
            unit.source,
            input_issues=(conflict,),
            attribution_refs=(),
            context=unit.source.context.model_copy(update={"producer_type": "other"}),
        )
        r = self.decide(
            replace(unit, source=source),
            Decision.HOLD,
            Quality.CONFLICT,
            "ANSIBLE_FACT_ALIAS_CONFLICT",
        )
        self.assertIn("PRODUCER_TYPE_CONFLICT", {i.code for i in r.blocking_issues})
        self.assertIn("SOURCE_EVIDENCE_MISSING", {i.code for i in r.blocking_issues})


class DecisionMatrixTests(DecisionCase):
    def test_stage_gates_hold_independent_of_successful_validation(self):
        unit = self.build_input(flow())
        for state in (
            "SOURCE_UNVERIFIED",
            "NO_MATCH",
            "RULE_CONFLICT",
            "INPUT_INVALID",
        ):
            with self.subTest(state=state):
                changed = replace(
                    unit,
                    classification=unit.classification.model_copy(
                        update={"status": state}
                    ),
                )
                self.decide(
                    changed,
                    Decision.HOLD,
                    Quality.INSUFFICIENT,
                    "CLASSIFICATION_BLOCKED",
                )
        for state in (
            MappingStatus.MISSING_DATA,
            MappingStatus.INVALID_DATA,
            MappingStatus.CONFLICT,
            MappingStatus.ERROR,
        ):
            with self.subTest(state=state):
                self.decide(
                    update_mapping(unit, status=state),
                    Decision.HOLD,
                    Quality.SATISFIED,
                    "MAPPING_BLOCKED",
                )
        changed = replace(
            unit,
            build=replace(
                unit.build,
                event_build_status=type(unit.build.event_build_status).REJECTED,
            ),
        )
        self.decide(changed, Decision.HOLD, Quality.SATISFIED, "BUILD_BLOCKED")

    def test_validation_data_invalid_unavailable_and_not_run(self):
        unit = self.build_input(flow())
        valid = unit.toolkit.validation
        report = valid.report_reference
        document = json.loads(report.report_json)
        document["validation"]["findings"] = [finding("validation_constraint_failed")]
        raw = wire(document)
        invalid = replace(
            valid,
            status=Validation.INVALID,
            findings=parse_report(raw).findings,
            report_reference=replace(
                report, report_json=raw, sha256=sha256(raw).hexdigest()
            ),
        )
        self.decide(
            replace(
                unit,
                toolkit=replace(
                    unit.toolkit,
                    validation=invalid,
                    original_validation=invalid,
                    operational_errors=(retry_error(unit),),
                ),
            ),
            Decision.HOLD,
            Quality.SATISFIED,
            "SCHEMA_INVALID",
        )
        for status, operational, expected, code in (
            (
                Validation.UNAVAILABLE,
                (retry_error(unit),),
                Decision.RETRY,
                "TOOLKIT_TIMEOUT",
            ),
            (
                Validation.UNAVAILABLE,
                (retry_error(unit, retryable=False),),
                Decision.HOLD,
                "SCHEMA_HASH_MISMATCH",
            ),
            (Validation.UNAVAILABLE, (), Decision.HOLD, "VALIDATION_UNAVAILABLE"),
            (Validation.NOT_RUN, (), Decision.HOLD, "VALIDATION_NOT_RUN"),
        ):
            with self.subTest(status=status, expected=expected):
                current = ValidationResult(status)
                self.decide(
                    replace(
                        unit,
                        toolkit=replace(
                            unit.toolkit,
                            validation=current,
                            original_validation=current,
                            operational_errors=operational,
                        ),
                    ),
                    expected,
                    Quality.SATISFIED,
                    code,
                )

    def test_warning_allowlist_default_and_explicit_policy(self):
        unit = self.build_input(flow(), fake=FakeToolkit("warning"))
        self.decide(
            unit, Decision.HOLD, Quality.SATISFIED, "TOOLKIT_WARNING_NOT_ALLOWED"
        )
        policies = dict(P0_POLICIES)
        policies["suricata.flow"] = replace(
            policies["suricata.flow"],
            version="1.1.0",
            allowed_warning_codes=frozenset({"validation_class_deprecated"}),
        )
        allowed = self.decide(
            unit,
            Decision.READY,
            Quality.SATISFIED,
            "validation_class_deprecated",
            engine=ProcessingDecisionEngine(EvidenceQualityEngine(policies)),
        )
        self.assertEqual(allowed.evidence_quality.policy_version, "1.1.0")
        with self.assertRaises(TypeError):
            P0_POLICIES["suricata.flow"] = policies["suricata.flow"]

    def test_failed_optional_enrichment_keeps_only_validated_original(self):
        unit = self.build_input(flow(), enrich=True, fake=FakeToolkit("enrich_crash"))
        self.decide(
            unit, Decision.READY, Quality.SATISFIED, "OPTIONAL_ENRICHMENT_FAILED"
        )
        policies = dict(P0_POLICIES)
        policies["suricata.flow"] = replace(
            policies["suricata.flow"], enrichment_optional=False
        )
        self.decide(
            unit,
            Decision.HOLD,
            Quality.SATISFIED,
            "ENRICHMENT_FAILED",
            engine=ProcessingDecisionEngine(EvidenceQualityEngine(policies)),
        )
        val = replace(unit.toolkit.validation, payload_sha256="0" * 64)
        self.decide(
            replace(
                unit,
                toolkit=replace(unit.toolkit, validation=val, original_validation=val),
            ),
            Decision.HOLD,
            Quality.CONFLICT,
            "VALIDATION_PAYLOAD_CONFLICT",
        )

    def test_unchanged_enrichment_and_post_validation_failures(self):
        for case, expected in (
            ("unchanged", Decision.READY),
            ("post_invalid", Decision.HOLD),
            ("post_timeout", Decision.RETRY),
        ):
            with self.subTest(case=case):
                unit = self.build_input(flow(), enrich=True, fake=FakeToolkit(case))
                self.decide(unit, expected, Quality.SATISFIED)
        unit = self.build_input(flow(), enrich=True)
        toolkit = replace(unit.toolkit, validation=unit.toolkit.original_validation)
        self.decide(
            replace(unit, toolkit=toolkit),
            Decision.HOLD,
            Quality.CONFLICT,
            "ENRICHED_PAYLOAD_CONFLICT",
        )

    def test_batch_is_independent_deterministic_and_preserves_both_blocker_and_retry(
        self,
    ):
        first = self.build_input(flow(), unit_id="first")
        second = self.build_input(ssh(), unit_id="second", fake=FakeToolkit("timeout"))
        third = self.build_input(facts(), unit_id="third")
        notice = InputEvidenceIssue(
            "ANSIBLE_FACT_ALIAS_CONFLICT", "CONFLICT", ("opaque:private-fixture",)
        )
        third = replace(third, source=replace(third.source, input_issues=(notice,)))
        items = (first, second, third)
        before = deepcopy(items)
        engine = ProcessingDecisionEngine()
        with (
            patch.object(
                ToolkitAdapter,
                "validate",
                side_effect=AssertionError("decision invoked Toolkit"),
            ),
            patch(
                "pathlib.Path.open",
                side_effect=AssertionError("decision opened storage"),
            ),
        ):
            results = engine.decide_batch(iter(items))
            self.assertEqual(results, engine.decide_batch(items))
        self.assertEqual(
            [r.processing_status for r in results],
            [Decision.READY, Decision.RETRY, Decision.HOLD],
        )
        self.assertEqual(
            [r.processing_unit_id for r in results], ["first", "second", "third"]
        )
        self.assertEqual(
            [r.evidence_quality.policy_id for r in results], list(P0_POLICIES)
        )
        self.assertEqual(items, before)
        self.assertTrue(
            all(r.toolkit_result is i.toolkit for i, r in zip(items, results))
        )
        self.assertNotIn("private-fixture", repr(results))
        bad = replace(
            second,
            source=replace(
                second.source,
                input_issues=(InputEvidenceIssue("SOURCE_CONTRADICTION", "CONFLICT"),),
            ),
        )
        result = self.decide(bad, Decision.HOLD, Quality.CONFLICT, "TOOLKIT_TIMEOUT")
        self.assertIn(
            "SOURCE_CONTRADICTION", {issue.code for issue in result.blocking_issues}
        )
        self.assertNotIn(
            "TOOLKIT_TIMEOUT", {issue.code for issue in result.blocking_issues}
        )


@unittest.skipUnless(
    TOOLKIT_EXECUTABLE.is_file(), "Pinned Toolkit artifact not provisioned"
)
class ToolkitEvidenceIntegrationTests(DecisionCase):
    def test_actual_toolkit_processing_results_for_three_p0_mappings(self):
        adapter = ToolkitAdapter()
        events = tuple(
            self.build_input(factory(), cli=adapter, enrich=True, unit_id=f"actual-{i}")
            for i, factory in enumerate((flow, ssh, facts))
        )
        for event, decision in zip(
            events, ProcessingDecisionEngine().decide_batch(events)
        ):
            with self.subTest(unit=decision.processing_unit_id):
                self.assertEqual(
                    event.toolkit.original_validation.status, Validation.VALID
                )
                self.assertEqual(event.toolkit.enrichment.status, "ENRICHED")
                self.assertEqual(decision.evidence_quality_status, Quality.SATISFIED)
                self.assertEqual(
                    decision.processing_status, Decision.READY, decision.reasons
                )
                self.assertEqual(
                    decision.validation_payload_sha256, event.toolkit.final.sha256
                )
                self.assertEqual(
                    decision.final_candidate_event, event.toolkit.final_candidate_event
                )
                self.assertEqual(
                    decision.toolkit_result.provenance.raw_refs,
                    event.toolkit.provenance.raw_refs,
                )
