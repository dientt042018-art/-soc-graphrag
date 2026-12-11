"""Gate the CDM5 Event Builder on a completed execution from the same snapshot."""

from soc_graphrag.cdm_core.contracts import (
    EventBuildIssue,
    MappingExecutionResult,
    MappingProvenance,
    MappingReference,
)

from ..mapping import MappingRegistry, MappingResult
from .models import EventBuildResult


class EventBuilderService:
    def __init__(self, registry: MappingRegistry) -> None:
        self._registry = registry
        self._builder = registry.event_builder()

    def build(self, mapped: MappingResult) -> EventBuildResult:
        def rejected(code: str, reason: str) -> EventBuildResult:
            return EventBuildResult(mapped, gate_issue=EventBuildIssue(code, reason))

        classification = mapped.classification
        execution = mapped.execution
        if classification.status != "CLASSIFIED":
            return rejected(
                "CLASSIFICATION_REQUIRED", "Candidate requires a classified mapping"
            )
        if mapped.integration_issue is not None:
            return rejected(
                mapped.integration_issue.code, mapped.integration_issue.message
            )
        if not isinstance(execution, MappingExecutionResult):
            return rejected(
                "MAPPING_RESULT_REQUIRED", "Candidate requires a CDM5 execution result"
            )
        if execution.committable is not True:
            return rejected(
                "MAPPING_NOT_COMMITTABLE",
                "Only a committable MAPPED result can build an event",
            )

        schema = self._registry.schema
        if (
            mapped.schema_version,
            mapped.schema_compile_version,
            mapped.schema_sha256,
        ) != (schema.version, schema.compile_version, schema.sha256):
            return rejected(
                "SCHEMA_SNAPSHOT_MISMATCH",
                "The schema reference differs from the builder snapshot",
            )
        if mapped.registry_snapshot is not self._registry:
            return rejected(
                "MAPPING_SNAPSHOT_MISMATCH",
                "Execution and builder must share one mapping snapshot",
            )

        ref = execution.mapping_ref
        if (
            not isinstance(ref, MappingReference)
            or ref != classification.selected_mapping_ref
            or ref.mapping_version != classification.mapping_version
            or ref.schema_version != schema.version
        ):
            return rejected(
                "MAPPING_REFERENCE_MISMATCH",
                "Classification, execution and schema references must agree",
            )
        prepared = self._registry.get_prepared(ref)
        if prepared is None or prepared is not mapped.prepared_mapping:
            return rejected(
                "MAPPING_REFERENCE_MISMATCH",
                "The prepared mapping differs from the execution snapshot",
            )
        if not _same_provenance(mapped, execution.provenance):
            return rejected(
                "MAPPING_PROVENANCE_MISMATCH",
                "Execution provenance differs from the builder evidence",
            )

        return EventBuildResult(mapped, native=self._builder.build(execution))


def _same_provenance(mapped: MappingResult, provenance: MappingProvenance) -> bool:
    evidence = mapped.source_evidence
    preparation = mapped.preparation
    if (
        evidence is None
        or preparation is None
        or not isinstance(provenance, MappingProvenance)
    ):
        return False
    source = evidence.provenance
    return (
        provenance.processing_run_id == source.processing_run_id
        and provenance.processing_unit_id == source.processing_unit_id
        and provenance.environment_id == evidence.context.environment_id
        and provenance.source_id == evidence.context.source_id
        and provenance.raw_refs == tuple(source.raw_refs)
        and preparation.raw_reference in provenance.raw_refs
    )
