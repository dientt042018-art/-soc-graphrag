"""Decide technical eligibility; investigative evidence quality is not assessed."""

import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from enum import StrEnum

from .event_builder import EventBuildStatus
from .evidence_quality import (
    EvidenceInput,
    EvidenceQualityAssessment,
    EvidenceQualityStatus,
    assess_technical_integrity,
)
from .reporting import MappingStatus
from .toolkit_adapter import ToolkitProcessingResult
from .toolkit_reports import SchemaValidationStatus

DECISION_POLICY_VERSION = "2.0.0"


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


# A schema report may be INVALID solely because an OCSF-required field outside
# the internal contract is absent. Preserve the real report/status, never relabel it.
_INTERNAL_REQUIRED = frozenset({"time", "class_uid", "activity_id", "type_uid", "category_uid", "metadata", "metadata.version"})


def _actually_missing(event: dict | None, path: str | None) -> bool:
    # Only resolve unambiguous concrete paths. Do not infer that an arbitrary
    # constraint violation or wildcard report represents a missing field.
    if event is None or path is None or not re.fullmatch(
        r"[A-Za-z0-9_-]+(?:\[[0-9]+\]|\.[A-Za-z0-9_-]+)*", path
    ):
        return False
    value = event
    parts = re.findall(r"[A-Za-z0-9_-]+|\[[0-9]+\]", path)
    for part in parts:
        if part.startswith("["):
            if not isinstance(value, list):
                return False
            index = int(part[1:-1])
            if index >= len(value):
                return False
            value = value[index]
        else:
            if not isinstance(value, dict):
                return False
            if part not in value:
                return True
            value = value[part]
    return False


def schema_report_acceptable(status, findings, event=None) -> bool:
    errors = tuple(f for f in findings if f.severity == "error")
    if status in _GOOD_VALIDATION:
        return not errors
    return status is SchemaValidationStatus.INVALID and bool(errors) and all(
        f.code == "validation_attribute_required_missing"
        and f.target_path not in _INTERNAL_REQUIRED
        and _actually_missing(event, f.target_path)
        for f in errors
    )


class ProcessingDecisionEngine:
    def decide(self, unit: EvidenceInput) -> ProcessingDecisionResult:
        toolkit = unit.toolkit
        validation = toolkit.validation
        enrichment = toolkit.enrichment
        assessment = assess_technical_integrity(unit)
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
        for criterion in assessment.criteria:
            for issue in criterion.issues:
                target = (
                    blockers
                    if issue.severity == "CONFLICT"
                    or (issue.severity == "INSUFFICIENT" and criterion.required)
                    else warnings
                )
                target.append(DecisionIssue(issue.code, issue.message))

        try:
            assessment_event = toolkit.final_candidate_event
        except ValueError:
            assessment_event = None
        if validation.status is SchemaValidationStatus.INVALID:
            if schema_report_acceptable(validation.status, validation.findings, assessment_event):
                warnings.append(DecisionIssue("OCSF_REQUIRED_FIELDS_MISSING", "OCSF conformance is incomplete; internal technical checks still apply."))
            else:
                blockers.append(DecisionIssue("SCHEMA_INVALID", "Toolkit reported errors other than permitted missing OCSF fields."))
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

        for finding in validation.findings:
            if finding.severity == "warning":
                warnings.append(DecisionIssue(finding.code, finding.message))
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
            and toolkit.original is not None
            and toolkit.final == toolkit.original
            and toolkit.validation == toolkit.original_validation
            and validation.status in _GOOD_VALIDATION
            and validation.payload_sha256 == toolkit.original.sha256
            and validation.report_reference is not None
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
                    "Classification, mapping and technical validation passed; investigative quality not assessed.",
                ),
            )
        return ProcessingDecisionResult(
            unit, assessment, status, reasons, tuple(blockers), tuple(warnings)
        )

    def decide_batch(
        self, units: Iterable[EvidenceInput]
    ) -> tuple[ProcessingDecisionResult, ...]:
        return tuple(self.decide(unit) for unit in units)
