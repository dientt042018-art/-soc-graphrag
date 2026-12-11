"""Classify a validated SOC build and stage writes with the original CDM5 runtime."""

from collections.abc import Mapping
from dataclasses import dataclass, field
from zoneinfo import ZoneInfo

from pydantic import ValidationError

from soc_graphrag.cdm_core.contracts import (
    ClassificationResult,
    InputEvidenceIssue,
    Issue,
    MappingExecutionResult,
    MappingInput,
    PreparedMapping,
    SourceEvidence,
)

from ..mapping_input import BuildResult, BuildStatus
from ..mapping_input.models import PreparationTrace
from ..mapping_input.provenance import input_digest
from .registry import MappingRegistry


@dataclass(frozen=True, slots=True)
class MappingResult:
    classification: ClassificationResult
    schema_version: str
    schema_compile_version: int
    schema_sha256: str
    preparation: PreparationTrace | None = field(repr=False)
    source_evidence: SourceEvidence | None = field(repr=False)
    input_issues: tuple[InputEvidenceIssue, ...]
    execution: MappingExecutionResult | None = field(default=None, repr=False)
    integration_issue: Issue | None = None
    registry_snapshot: MappingRegistry | None = field(
        default=None, repr=False, compare=False
    )
    prepared_mapping: PreparedMapping | None = field(
        default=None, repr=False, compare=False
    )


def _evidence_issue(
    event: MappingInput,
    evidence: SourceEvidence,
    trace: PreparationTrace,
    issues: tuple[InputEvidenceIssue, ...],
) -> str | None:
    context = event.source_context
    provenance = event.provenance
    ref = trace.raw_reference
    if (
        provenance.raw_refs != [ref]
        or ref.get("kind") != "cdm.raw.record.v1"
        or ref.get("environment_id") != context.environment_id
        or ref.get("source_id") != context.source_id
    ):
        return "RAW_PROVENANCE_MISMATCH"
    if (
        evidence.context != context
        or evidence.provenance != provenance
        or evidence.input_issues != issues
        or any(issue.kind == "CONFLICT" for issue in issues)
    ):
        return "SOURCE_EVIDENCE_MISMATCH"

    proof = trace.producer_attestation
    if proof is None:
        if context.producer_type is not None or evidence.attribution_refs:
            return "PRODUCER_EVIDENCE_REQUIRED"
    elif (
        context.producer_type != proof.producer_type
        or context.original_event_type != proof.original_event_type
        or evidence.attribution_refs != proof.references
        or proof.parser_config_reference != trace.parser_config_reference
        or proof.semantic_rule != trace.parsing_evidence.original_event_type_rule
        or proof.semantic_rule not in trace.parsing_evidence.matched_rules
        or not trace.parsing_evidence.field_refs
        or ref.get("raw_record_id") != str(proof.scope.raw_record_id)
        or ref.get("sha256") != proof.scope.payload_sha256
        or context.environment_id != str(proof.scope.environment_id)
        or context.source_id != str(proof.scope.source_id)
        or proof.scope.binding_id != trace.source_binding_id
        or not proof.scope.valid_from
        <= trace.source_received_at
        < proof.scope.valid_until
    ):
        return "PRODUCER_EVIDENCE_MISMATCH"

    time = evidence.time
    if (time.context if time else None) != context.trusted_time_context or (
        time is not None and not time.references
    ):
        return "TIME_EVIDENCE_MISMATCH"
    return None


class MappingService:
    def __init__(
        self,
        registry: MappingRegistry,
        *,
        time_zones: Mapping[str, ZoneInfo] | None = None,
    ) -> None:
        self._registry = registry
        self._classifier = registry.classifier()
        self._runtime = registry.runtime(time_zones=time_zones)

    def map(self, built: BuildResult) -> MappingResult:
        schema = self._registry.schema

        def result(
            classification: ClassificationResult,
            execution: MappingExecutionResult | None = None,
            issue: Issue | None = None,
            prepared: PreparedMapping | None = None,
        ) -> MappingResult:
            return MappingResult(
                classification,
                schema.version,
                schema.compile_version,
                schema.sha256,
                built.trace,
                built.source_evidence,
                built.issues,
                execution,
                issue,
                registry_snapshot=self._registry,
                prepared_mapping=prepared,
            )

        def invalid(code: str) -> MappingResult:
            issue = Issue(
                code=code,
                location="build",
                message="Mapping requires an intact builder result with consistent evidence",
            )
            return result(
                ClassificationResult(
                    status="INPUT_INVALID",
                    decision_reason=issue.message,
                    issues=(issue,),
                )
            )

        if built.status is not BuildStatus.BUILT:
            return invalid("BUILD_REQUIRED")
        if not (
            isinstance(built.mapping_input, MappingInput)
            and isinstance(built.source_evidence, SourceEvidence)
            and isinstance(built.trace, PreparationTrace)
        ):
            return invalid("INCOMPLETE_BUILD")
        try:
            wire = built.mapping_input.model_dump(exclude_unset=True)
            event = MappingInput.model_validate(wire)
        except ValidationError:
            return invalid("INVALID_MAPPING_INPUT")
        if code := _evidence_issue(
            event, built.source_evidence, built.trace, built.issues
        ):
            return invalid(code)
        if input_digest(event) != built.trace.input_sha256:
            return invalid("MAPPING_INPUT_CHANGED")

        classification = self._classifier.classify(wire)
        if classification.status != "CLASSIFIED":
            return result(classification)

        ref = classification.selected_mapping_ref
        prepared = self._registry.get_prepared(ref) if ref is not None else None
        if prepared is None:
            issue = Issue(
                code="MAPPING_REFERENCE_MISMATCH",
                location="classification.selected_mapping_ref",
                message="The complete reference is absent from the mapping snapshot",
            )
            return result(classification, issue=issue)

        return result(
            classification,
            self._runtime.execute(event, classification),
            prepared=prepared,
        )
