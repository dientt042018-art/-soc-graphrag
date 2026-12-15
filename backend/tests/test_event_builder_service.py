from dataclasses import replace

import pytest
from test_mapping_input_builder import context, pipeline, without_recognized_producer
from test_mapping_runtime_integration import built_for

from soc_graphrag.cdm_core.contracts import Issue
from soc_graphrag.modules.normalization.event_builder import EventBuilderService
from soc_graphrag.modules.normalization.mapping import MappingRegistry, MappingService
from soc_graphrag.modules.normalization.mapping_input import MappingInputBuilder

parser_fixture = pipeline


@pytest.fixture(scope="module")
def snapshot():
    return MappingRegistry.from_directory(allow_draft=True)


@pytest.fixture
def mapped(snapshot, parser_fixture):
    return MappingService(snapshot).map(built_for(parser_fixture("suricata")))


@pytest.mark.parametrize(
    ("change", "code"),
    [
        ("missing_execution", "MAPPING_RESULT_REQUIRED"),
        ("integration_issue", "MAPPING_REFERENCE_MISMATCH"),
        ("schema_version", "SCHEMA_SNAPSHOT_MISMATCH"),
        ("schema_compile_version", "SCHEMA_SNAPSHOT_MISMATCH"),
        ("schema_digest", "SCHEMA_SNAPSHOT_MISMATCH"),
        ("different_registry", "MAPPING_SNAPSHOT_MISMATCH"),
        ("different_prepared", "MAPPING_REFERENCE_MISMATCH"),
        ("different_ref", "MAPPING_REFERENCE_MISMATCH"),
        ("different_decision_version", "MAPPING_REFERENCE_MISMATCH"),
        ("different_unit", "MAPPING_PROVENANCE_MISMATCH"),
        ("different_raw_ref", "MAPPING_PROVENANCE_MISMATCH"),
        ("missing_source_evidence", "MAPPING_PROVENANCE_MISMATCH"),
    ],
)
def test_rejects_mismatched_handoff(snapshot, mapped, monkeypatch, change, code):
    before = mapped
    if change == "missing_execution":
        mapped = replace(mapped, execution=None)
    elif change == "integration_issue":
        mapped = replace(
            mapped,
            integration_issue=Issue(
                code="MAPPING_REFERENCE_MISMATCH",
                location="classification.selected_mapping_ref",
                message="Upstream could not find the reference",
            ),
        )
    elif change == "schema_version":
        mapped = replace(mapped, schema_version="1.6.0")
    elif change == "schema_compile_version":
        mapped = replace(mapped, schema_compile_version=2)
    elif change == "schema_digest":
        mapped = replace(mapped, schema_sha256="0" * 64)
    elif change == "different_registry":
        # Same refs and schema, independently loaded PreparedMapping objects.
        snapshot = MappingRegistry.from_directory(
            allow_draft=True, schema=snapshot.schema
        )
        assert snapshot.references == before.registry_snapshot.references
    elif change == "different_prepared":
        mapped = replace(mapped, prepared_mapping=replace(mapped.prepared_mapping))
    elif change == "different_ref":
        ref = mapped.execution.mapping_ref.model_copy(
            update={"config_sha256": "0" * 64}
        )
        mapped = replace(mapped, execution=replace(mapped.execution, mapping_ref=ref))
    elif change == "different_decision_version":
        decision = mapped.classification.model_copy(
            update={"mapping_version": "99.1.0"}
        )
        mapped = replace(mapped, classification=decision)
    elif change == "different_unit":
        provenance = replace(
            mapped.execution.provenance, processing_unit_id="another-unit"
        )
        mapped = replace(
            mapped, execution=replace(mapped.execution, provenance=provenance)
        )
    elif change == "different_raw_ref":
        provenance = replace(mapped.execution.provenance, raw_refs=("fixture:other",))
        mapped = replace(
            mapped, execution=replace(mapped.execution, provenance=provenance)
        )
    elif change == "missing_source_evidence":
        mapped = replace(mapped, source_evidence=None)

    service = EventBuilderService(snapshot)
    monkeypatch.setattr(
        service._builder,
        "build",
        lambda *_: pytest.fail("Native builder called after a failed gate"),
    )
    result = service.build(mapped)
    assert result.mapping is mapped
    assert result.event_build_status == "REJECTED"
    assert result.processing_status == "HOLD"
    assert result.candidate_event is None and result.native is None
    assert result.event_build_issues[0].code == code
    if change == "integration_issue":
        assert result.event_build_issues[0].reason == mapped.integration_issue.message


@pytest.mark.parametrize(
    "status", ["SOURCE_UNVERIFIED", "NO_MATCH", "RULE_CONFLICT", "INPUT_INVALID"]
)
def test_rejects_upstream_classification_without_losing_findings(
    snapshot, parser_fixture, status
):
    parsed = parser_fixture("suricata")
    mapped = MappingService(snapshot).map(
        MappingInputBuilder().build(without_recognized_producer(parsed), context())
    )
    if status != "SOURCE_UNVERIFIED":
        decision = mapped.classification.model_copy(
            update={
                "status": status,
                "issues": (
                    Issue(
                        code="FIXTURE_FINDING", location="fixture", message="Retained"
                    ),
                ),
            }
        )
        mapped = replace(mapped, classification=decision)

    result = EventBuilderService(snapshot).build(mapped)
    assert result.mapping.classification.status == status
    assert result.mapping.classification.issues == mapped.classification.issues
    assert result.mapping.input_issues == mapped.input_issues
    assert result.event_build_issues[0].code == "CLASSIFICATION_REQUIRED"
    assert result.candidate_event is None


@pytest.mark.parametrize(
    ("mode", "code", "target"),
    [
        ("missing_time", "REQUIRED_EVENT_FIELD", "time"),
        ("incorrect_type", "TARGET_TYPE", "severity_id"),
        ("unexpected_path", "UNPLANNED_TARGET", "metadata.correlation_uid"),
    ],
)
def test_native_rejection_preserves_diagnostic_codes(
    snapshot, mapped, mode, code, target
):
    original = mapped.execution.staged_writes
    if mode == "missing_time":
        staged = tuple(write for write in original if write.target_path != target)
    elif mode == "incorrect_type":
        staged = tuple(
            replace(write, value=False) if write.target_path == target else write
            for write in original
        )
    else:
        staged = (*original, replace(original[0], target_path=target))
    execution = replace(mapped.execution, staged_writes=staged)
    result = EventBuilderService(snapshot).build(replace(mapped, execution=execution))
    assert result.event_build_status == "REJECTED"
    assert result.processing_status == "HOLD"
    assert result.candidate_event is None
    assert result.native.mapping_result is execution
    assert result.event_build_issues[0].code == code
    assert result.event_build_issues[0].target_path == target
    assert mapped.execution.staged_writes == original


def test_preserves_ordered_provenance_without_aliasing(snapshot, mapped):
    original = mapped.execution.provenance.raw_refs[0]
    refs = (original, {"kind": "fixture", "record": "second"})
    evidence = mapped.source_evidence
    with_two_refs = replace(
        mapped,
        source_evidence=replace(
            evidence,
            provenance=evidence.provenance.model_copy(update={"raw_refs": list(refs)}),
        ),
        execution=replace(
            mapped.execution,
            provenance=replace(mapped.execution.provenance, raw_refs=refs),
        ),
    )
    service = EventBuilderService(snapshot)
    result = service.build(with_two_refs)
    assert result.provenance.raw_refs == refs
    result.provenance.raw_refs[1]["record"] = "changed"
    assert refs[1]["record"] == "second"

    reversed_refs = replace(with_two_refs.execution.provenance, raw_refs=refs[::-1])
    rejected = service.build(
        replace(
            with_two_refs,
            execution=replace(with_two_refs.execution, provenance=reversed_refs),
        )
    )
    assert rejected.candidate_event is None
    assert rejected.event_build_issues[0].code == "MAPPING_PROVENANCE_MISMATCH"
