"""Apply the MP.01 eligibility gates to assessed evidence and Toolkit results."""

from collections.abc import Iterable
from dataclasses import dataclass, field
from enum import StrEnum

from .event_builder import EventBuildStatus
from .evidence_quality import (
    EvidenceInput,
    EvidenceQualityAssessment,
    EvidenceQualityEngine,
    EvidenceQualityStatus,
)
from .reporting import MappingStatus
from .toolkit_adapter import ToolkitProcessingResult
from .toolkit_reports import SchemaValidationStatus

DECISION_POLICY_VERSION = "1.0.0"


class ProcessingStatus(StrEnum):
    PENDING_VALIDATION = "PENDING_VALIDATION"
    READY = "READY"
    HOLD = "HOLD"
    RETRY = "RETRY"


@dataclass(frozen=True, slots=True)
class DecisionIssue:
    code: str
    message: str


@dataclass(frozen=True, slots=True)
class ProcessingDecisionResult:
    input: EvidenceInput = field(repr=False)
    evidence_quality: EvidenceQualityAssessment
    processing_status: ProcessingStatus
    reasons: tuple[DecisionIssue, ...]
    blocking_issues: tuple[DecisionIssue, ...]
    non_blocking_warnings: tuple[DecisionIssue, ...]
    decision_policy_version: str = DECISION_POLICY_VERSION

    @property
    def toolkit_result(self) -> ToolkitProcessingResult:
        return self.input.toolkit

    @property
    def provenance(self):
        return self.toolkit_result.provenance

    @property
    def processing_run_id(self):
        return self.provenance.processing_run_id if self.provenance else None

    @property
    def processing_unit_id(self):
        return self.provenance.processing_unit_id if self.provenance else None

    @property
    def environment_id(self):
        return self.provenance.environment_id if self.provenance else None

    @property
    def source_id(self):
        return self.provenance.source_id if self.provenance else None

    @property
    def raw_refs(self):
        return self.provenance.raw_refs if self.provenance else ()

    @property
    def mapping_ref(self):
        return self.toolkit_result.mapping_ref

    @property
    def mapping_status(self):
        return self.input.mapping.status if self.input.mapping else None

    @property
    def classification_status(self):
        return self.input.classification.status if self.input.classification else None

    @property
    def event_build_status(self):
        return self.input.build.event_build_status if self.input.build else None

    @property
    def schema_validation_status(self):
        return self.toolkit_result.schema_validation_status

    @property
    def evidence_quality_status(self) -> EvidenceQualityStatus:
        return self.evidence_quality.status

    @property
    def toolkit_findings(self):
        return self.toolkit_result.validation.findings

    @property
    def toolkit_report_reference(self):
        return self.toolkit_result.validation.report_reference

    @property
    def validation_payload_sha256(self):
        return self.toolkit_result.validation.payload_sha256

    @property
    def final_candidate_event(self):
        try:
            return self.toolkit_result.final_candidate_event
        except ValueError:
            return None

    @property
    def decision_reason_codes(self) -> tuple[str, ...]:
        return tuple(issue.code for issue in self.reasons)

    @property
    def retryable(self) -> bool:
        return self.processing_status is ProcessingStatus.RETRY

    @property
    def eligible_for_normalized_storage(self) -> bool:
        return self.processing_status is ProcessingStatus.READY

    @property
    def eligible_for_primary_knowledge_graph(self) -> bool:
        return self.processing_status is ProcessingStatus.READY


_GOOD_VALIDATION = frozenset(
    {SchemaValidationStatus.VALID, SchemaValidationStatus.VALID_WITH_WARNINGS}
)
_VALIDATION_STAGES = frozenset(
    {"environment", "validation", "post_enrichment_validation"}
)


class ProcessingDecisionEngine:
    def __init__(self, evidence_engine: EvidenceQualityEngine | None = None):
        self.evidence_engine = (
            evidence_engine if evidence_engine is not None else EvidenceQualityEngine()
        )

    def decide(self, unit: EvidenceInput) -> ProcessingDecisionResult:
        toolkit = unit.toolkit
        validation = toolkit.validation
        enrichment = toolkit.enrichment
        assessment = self.evidence_engine.assess(unit)
        policy = self.evidence_engine.policy_for(unit)
        blockers = []
        warnings = []
        classification = unit.classification
        mapping = unit.mapping
        build = unit.build
        if not classification or classification.status != "CLASSIFIED":
            blockers.append(
                DecisionIssue(
                    "CLASSIFICATION_BLOCKED",
                    "Classification must select one verified mapping.",
                )
            )
        if (
            not mapping
            or mapping.status is not MappingStatus.MAPPED
            or not mapping.committable
        ):
            blockers.append(
                DecisionIssue("MAPPING_BLOCKED", "Mapping must be committable.")
            )
        if (
            not build
            or build.event_build_status is not EventBuildStatus.BUILT
            or build.candidate_event is None
        ):
            blockers.append(
                DecisionIssue("BUILD_BLOCKED", "A BUILT Candidate Event is required.")
            )
        if toolkit.final is None:
            blockers.append(
                DecisionIssue(
                    "FINAL_CANDIDATE_REQUIRED",
                    "Toolkit must retain a final Candidate Event.",
                )
            )
        if assessment.status is not EvidenceQualityStatus.SATISFIED:
            blockers.append(
                DecisionIssue(
                    f"EVIDENCE_{assessment.status}",
                    "The applicable evidence policy must be satisfied.",
                )
            )
        for criterion in assessment.criteria:
            for issue in criterion.issues:
                target = (
                    blockers
                    if issue.severity == "CONFLICT"
                    or (issue.severity == "INSUFFICIENT" and criterion.required)
                    else warnings
                )
                target.append(DecisionIssue(issue.code, issue.message))

        if validation.status is SchemaValidationStatus.INVALID:
            blockers.append(
                DecisionIssue(
                    "SCHEMA_INVALID", "Toolkit reported OCSF validation errors."
                )
            )
        elif validation.status is SchemaValidationStatus.NOT_RUN:
            blockers.append(
                DecisionIssue(
                    "VALIDATION_NOT_RUN", "Validation has not been run for this event."
                )
            )
        elif validation.status not in _GOOD_VALIDATION | {
            SchemaValidationStatus.UNAVAILABLE
        }:
            blockers.append(
                DecisionIssue(
                    "UNKNOWN_VALIDATION_STATUS",
                    "Validation status is outside the processing contract.",
                )
            )

        warning_codes = policy.allowed_warning_codes if policy else frozenset()
        for finding in validation.findings:
            if finding.severity == "warning":
                issue = DecisionIssue(finding.code, finding.message)
                if finding.code in warning_codes:
                    warnings.append(issue)
                else:
                    blockers.append(
                        DecisionIssue(
                            "TOOLKIT_WARNING_NOT_ALLOWED",
                            f"Toolkit warning {finding.code} is outside the policy allowlist.",
                        )
                    )
            elif finding.severity == "error" and validation.status in _GOOD_VALIDATION:
                blockers.append(
                    DecisionIssue(
                        "VALIDATION_FINDING_CONFLICT",
                        "A reported error contradicts the successful validation status.",
                    )
                )
        if validation.status is SchemaValidationStatus.VALID_WITH_WARNINGS and not any(
            f.severity == "warning" for f in validation.findings
        ):
            blockers.append(
                DecisionIssue(
                    "TOOLKIT_WARNINGS_MISSING",
                    "Warning status has no recorded warnings to assess.",
                )
            )

        original_eligible = (
            enrichment.status == "FAILED"
            and policy is not None
            and policy.enrichment_optional
            and toolkit.original is not None
            and toolkit.final == toolkit.original
            and toolkit.validation == toolkit.original_validation
            and validation.status in _GOOD_VALIDATION
            and validation.payload_sha256 == toolkit.original.sha256
            and validation.report_reference is not None
            and assessment.status is EvidenceQualityStatus.SATISFIED
        )
        if enrichment.status not in (
            "NOT_REQUESTED",
            "UNCHANGED",
            "ENRICHED",
            "FAILED",
            "NOT_RUN",
        ):
            blockers.append(
                DecisionIssue(
                    "UNKNOWN_ENRICHMENT_STATUS",
                    "Enrichment status is outside the Toolkit contract.",
                )
            )
        elif enrichment.status == "FAILED":
            issue = DecisionIssue(
                "OPTIONAL_ENRICHMENT_FAILED"
                if original_eligible
                else "ENRICHMENT_FAILED",
                "Toolkit enrichment failed. The validated original is retained.",
            )
            (warnings if original_eligible else blockers).append(issue)
        elif enrichment.status == "NOT_RUN" and validation.status in _GOOD_VALIDATION:
            blockers.append(
                DecisionIssue(
                    "ENRICHMENT_NOT_RUN",
                    "The requested enrichment has no recorded outcome.",
                )
            )

        retry_reasons = []
        for error in toolkit.operational_errors:
            issue = DecisionIssue(
                error.code,
                f"Toolkit reported an operational issue during {error.stage}.",
            )
            if (
                original_eligible
                and error.stage == "enrichment"
                and error in enrichment.operational_errors
            ):
                warnings.append(issue)
            elif (
                validation.status is SchemaValidationStatus.UNAVAILABLE
                and error.retryable
                and error.stage in _VALIDATION_STAGES
            ):
                retry_reasons.append(issue)
            else:
                blockers.append(issue)
        if (
            validation.status is SchemaValidationStatus.UNAVAILABLE
            and not retry_reasons
        ):
            blockers.append(
                DecisionIssue(
                    "VALIDATION_UNAVAILABLE",
                    "No explicitly retryable validation result is available.",
                )
            )

        if blockers:
            status = ProcessingStatus.HOLD
            reasons = (*blockers, *retry_reasons)
        elif retry_reasons:
            status = ProcessingStatus.RETRY
            reasons = tuple(retry_reasons)
        else:
            status = ProcessingStatus.READY
            reasons = (
                DecisionIssue(
                    "PROCESSING_GATES_SATISFIED",
                    "Classification, mapping, validation and evidence quality passed.",
                ),
            )
        return ProcessingDecisionResult(
            unit, assessment, status, reasons, tuple(blockers), tuple(warnings)
        )

    def decide_batch(
        self, units: Iterable[EvidenceInput]
    ) -> tuple[ProcessingDecisionResult, ...]:
        return tuple(self.decide(unit) for unit in units)
