import subprocess
from dataclasses import replace
from hashlib import sha256
from unittest.mock import Mock

import pytest
from test_mapping_input_builder import (
    context,
    pipeline,
    without_parsed_fields,
    without_recognized_producer,
)
from test_mapping_runtime_integration import built_for

from soc_graphrag.cdm_core.mapping_engine.evidence_quality import InputEvidenceIssue
from soc_graphrag.cdm_core.mapping_engine.toolkit_adapter import (
    EventSnapshot,
    ToolkitAdapter,
)
from soc_graphrag.cdm_core.resources import TOOLKIT_EXECUTABLE
from soc_graphrag.modules.normalization.event_builder import EventBuilderService
from soc_graphrag.modules.normalization.mapping import MappingRegistry, MappingService
from soc_graphrag.modules.normalization.mapping_input import MappingInputBuilder
from soc_graphrag.modules.normalization.validation import ValidationService

parser_fixture = pipeline
requires_toolkit = pytest.mark.skipif(
    not TOOLKIT_EXECUTABLE.is_file(), reason="Pinned Toolkit artifact not provisioned"
)


@pytest.fixture(scope="module")
def registry():
    return MappingRegistry.from_directory(allow_draft=True)


@pytest.fixture
def candidate(registry, parser_fixture):
    mapped = MappingService(registry).map(built_for(parser_fixture("suricata")))
    built = EventBuilderService(registry).build(mapped)
    assert built.event_build_status == "BUILT"
    return built


def assert_identity(result, built):
    decision = result.decision
    provenance = built.provenance
    assert result.build is built
    assert decision.input.build is built.native
    assert decision.input.classification is built.mapping.classification
    assert decision.input.source is built.mapping.source_evidence
    assert decision.processing_run_id == provenance.processing_run_id
    assert decision.processing_unit_id == provenance.processing_unit_id
    assert decision.environment_id == provenance.environment_id
    assert decision.source_id == provenance.source_id
    assert decision.raw_refs == provenance.raw_refs
    assert decision.mapping_ref == provenance.mapping_ref
    assert decision.provenance.transform_revisions == provenance.transform_revisions


def assert_eligibility(result, eligible):
    assert result.eligible_for_normalized_storage is eligible
    assert result.eligible_for_primary_knowledge_graph is eligible


@requires_toolkit
@pytest.mark.parametrize(
    ("case", "schema", "quality", "status", "reason"),
    [
        ("valid", "VALID", "NOT_ASSESSED", "READY", "PROCESSING_GATES_SATISFIED"),
        ("schema-invalid", "INVALID", "NOT_ASSESSED", "HOLD", "SCHEMA_INVALID"),
        ("no-attribution", "VALID", "NOT_ASSESSED", "READY", "PROCESSING_GATES_SATISFIED"),
    ],
)
def test_real_toolkit_validation_and_evidence_policy(
    candidate, case, schema, quality, status, reason
):
    if case == "schema-invalid":
        # Bypass the prior builder gate solely to send a malformed event to the real CLI.
        malformed = {**candidate.candidate_event, "severity_id": "invalid"}
        candidate = replace(
            candidate, native=replace(candidate.native, candidate_event=malformed)
        )
    if case == "no-attribution":
        evidence = replace(candidate.mapping.source_evidence, attribution_refs=())
        candidate = replace(
            candidate, mapping=replace(candidate.mapping, source_evidence=evidence)
        )

    snapshot = EventSnapshot.capture(candidate.candidate_event)
    result = ValidationService().validate(candidate)
    decision = result.decision
    toolkit = decision.toolkit_result
    assert_identity(result, candidate)
    assert result.schema_validation_status == schema
    assert result.evidence_quality_status == quality
    assert result.processing_status == status
    assert reason in decision.decision_reason_codes
    assert_eligibility(result, status == "READY")
    assert toolkit.validation.execution.exit_code == (1 if schema == "INVALID" else 0)
    assert toolkit.enrichment.status == "NOT_REQUESTED"
    assert snapshot == toolkit.final == toolkit.original
    assert toolkit.final.json_bytes == snapshot.json_bytes
    assert EventSnapshot.capture(candidate.candidate_event) == snapshot
    report = decision.toolkit_report_reference
    assert report.correlation_id == toolkit.validation.correlation_id
    assert report.input_sha256 == decision.validation_payload_sha256 == snapshot.sha256
    assert sha256(report.report_json).hexdigest() == report.sha256
    if schema == "INVALID":
        assert any(
            finding.severity == "error" and finding.target_path == "severity_id"
            for finding in decision.toolkit_findings
        )


@pytest.mark.parametrize("classified", [False, True])
def test_upstream_failures_hold_before_toolkit(registry, parser_fixture, classified):
    parsed = parser_fixture("openssh")
    upstream = (
        built_for(without_parsed_fields(parsed, "user"))
        if classified
        else MappingInputBuilder().build(without_recognized_producer(parsed), context())
    )
    mapped = MappingService(registry).map(upstream)
    built = EventBuilderService(registry).build(mapped)
    assert built.event_build_status == "REJECTED"

    toolkit = Mock(spec=ToolkitAdapter)
    result = ValidationService(toolkit=toolkit).validate(built)

    toolkit.validate.assert_not_called()
    assert result.build is built and result.build.mapping is mapped
    assert result.decision is None
    assert result.processing_status == "HOLD"
    assert result.schema_validation_status == "NOT_RUN"
    assert result.evidence_quality_status == "NOT_ASSESSED"
    assert_eligibility(result, False)
    if classified:
        assert mapped.execution.status == "MISSING_DATA"
        assert any(
            i.code == "REQUIRED_TARGET_MISSING" for i in mapped.execution.mapping_issues
        )
    else:
        assert mapped.classification.status == "SOURCE_UNVERIFIED"
        assert any(i.code == "PRODUCER_EVIDENCE_MISSING" for i in mapped.input_issues)


def test_missing_ssh_time_stops_before_toolkit(registry, parser_fixture):
    parsed = parser_fixture("openssh")
    mapped = MappingService(registry).map(
        MappingInputBuilder().build(parsed, context())
    )
    candidate = EventBuilderService(registry).build(mapped)
    toolkit = Mock(spec=ToolkitAdapter)
    result = ValidationService(toolkit).validate(candidate)
    assert mapped.execution.status == "MISSING_DATA"
    assert candidate.event_build_status == "REJECTED"
    assert result.processing_status == "HOLD"
    assert result.schema_validation_status == "NOT_RUN"
    assert_eligibility(result, False)
    toolkit.validate.assert_not_called()


@requires_toolkit
@pytest.mark.parametrize("extra_schema_error", [False, True])
def test_toolkit_missing_ssh_time_is_not_eligible(
    registry, parser_fixture, extra_schema_error
):
    from test_mapping_input_builder import time_evidence

    parsed = parser_fixture("openssh")
    timed = context(
        time=time_evidence(parsed.parsed_record, year=2022, utc_offset="+00:00")
    )
    mapped = MappingService(registry).map(MappingInputBuilder().build(parsed, timed))
    candidate = EventBuilderService(registry).build(mapped)
    assert (
        candidate.event_build_status == "BUILT"
        and type(candidate.candidate_event["time"]) is int
    )
    payload = {
        key: value for key, value in candidate.candidate_event.items() if key != "time"
    }
    if extra_schema_error:
        payload["severity_id"] = "invalid"
    candidate = replace(
        candidate, native=replace(candidate.native, candidate_event=payload)
    )
    result = ValidationService().validate(candidate)
    assert result.schema_validation_status == "INVALID"
    assert result.processing_status == "HOLD"
    assert "SCHEMA_INVALID" in result.decision.decision_reason_codes
    assert_eligibility(result, False)
    findings = {
        (f.code, f.target_path)
        for f in result.decision.toolkit_findings
        if f.severity == "error"
    }
    expected = {("validation_attribute_required_missing", "time")}
    if extra_schema_error:
        expected.add(("validation_attribute_wrong_type", "severity_id"))
    assert findings == expected


def test_missing_toolkit_reports_retry(candidate, tmp_path):
    toolkit = ToolkitAdapter(executable=tmp_path / "missing.exe")
    result = ValidationService(toolkit=toolkit).validate(candidate)
    assert_identity(result, candidate)
    assert result.schema_validation_status == "UNAVAILABLE"
    assert result.evidence_quality_status == "NOT_ASSESSED"
    assert result.processing_status == "RETRY"
    assert result.decision.retryable
    assert "EXECUTABLE_UNAVAILABLE" in result.decision.decision_reason_codes
    assert result.decision.toolkit_report_reference is None
    assert_eligibility(result, False)


@requires_toolkit
@pytest.mark.parametrize("sufficient", [True, False])
def test_timeout_preserves_diagnostics_and_hold_precedence(
    candidate, monkeypatch, sufficient
):
    if not sufficient:
        previous = candidate.mapping.source_evidence
        evidence = replace(previous, input_issues=(*previous.input_issues, InputEvidenceIssue("SOURCE_CONTRADICTION", "CONFLICT")))
        candidate = replace(
            candidate, mapping=replace(candidate.mapping, source_evidence=evidence)
        )

    # Keep the real executable hash and version probe. Simulate a timeout at validation.
    real_run = subprocess.run

    def timeout_on_validation(arguments, **kwargs):
        if arguments[1:] == ["--version"]:
            return real_run(arguments, **kwargs)
        raise subprocess.TimeoutExpired(arguments, kwargs["timeout"])

    monkeypatch.setattr(subprocess, "run", timeout_on_validation)
    result = ValidationService().validate(candidate)
    assert_identity(result, candidate)
    assert result.schema_validation_status == "UNAVAILABLE"
    assert result.evidence_quality_status == "NOT_ASSESSED"
    assert result.processing_status == ("RETRY" if sufficient else "HOLD")
    assert result.decision.retryable is sufficient
    (error,) = result.decision.toolkit_result.operational_errors
    assert (error.code, error.stage, error.retryable) == (
        "TOOLKIT_TIMEOUT",
        "validation",
        True,
    )
    assert error.processing_unit_id == candidate.provenance.processing_unit_id
    assert result.decision.toolkit_result.final == EventSnapshot.capture(
        candidate.candidate_event
    )
    assert_eligibility(result, False)
