"""Assess the evidence already produced by the CDM P0 pipeline."""

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from hashlib import sha256
from pathlib import Path
from types import MappingProxyType
from typing import Literal

from .config import SCHEMA_VERSION
from .event_builder import EventBuildResult
from .models import (
    ClassificationResult,
    MappingReference,
    Provenance,
    RawReference,
    SourceContext,
    TrustedTimeContext,
)
from .toolkit_adapter import (
    SCHEMA_SHA256,
    TOOLKIT_VERSION,
    EventSnapshot,
    ToolkitProcessingResult,
)
from .toolkit_reports import SchemaValidationStatus, parse_report
from .transform_runtime_types import TransformStatus


class EvidenceQualityStatus(StrEnum):
    NOT_ASSESSED = "NOT_ASSESSED"
    SATISFIED = "SATISFIED"
    INSUFFICIENT = "INSUFFICIENT"
    CONFLICT = "CONFLICT"


@dataclass(frozen=True, slots=True)
class TimeEvidence:
    """Upstream attestation about the context used for this processing unit."""

    origin: Literal["adapter", "parser", "manifest", "collection_system", "ingestion_metadata"]
    context: TrustedTimeContext = field(repr=False)
    references: tuple[RawReference, ...] = field(repr=False)
    ambiguous_local_time: bool = False
    fold_references: tuple[RawReference, ...] = field(default=(), repr=False)


@dataclass(frozen=True, slots=True)
class InputEvidenceIssue:
    """A structured finding from the Adapter or Parser trust boundary."""

    code: str
    kind: Literal["INSUFFICIENT", "CONFLICT", "WARNING"]
    references: tuple[RawReference, ...] = field(default=(), repr=False)


@dataclass(frozen=True, slots=True)
class SourceEvidence:
    context: SourceContext = field(repr=False)
    provenance: Provenance = field(repr=False)
    attribution_refs: tuple[RawReference, ...] = field(default=(), repr=False)
    time: TimeEvidence | None = field(default=None, repr=False)
    input_issues: tuple[InputEvidenceIssue, ...] = field(default=(), repr=False)


@dataclass(frozen=True, slots=True)
class EvidenceInput:
    toolkit: ToolkitProcessingResult = field(repr=False)
    classification: ClassificationResult | None = field(default=None, repr=False)
    build: EventBuildResult | None = field(default=None, repr=False)
    source: SourceEvidence | None = field(default=None, repr=False)

    @property
    def mapping(self):
        return self.build.mapping_result if self.build else None


@dataclass(frozen=True, slots=True)
class Lineage:
    target: str
    source_ref: str
    transform: str


@dataclass(frozen=True, slots=True)
class EvidencePolicy:
    mapping_id: str
    version: str
    producer: str
    event_type: str
    entities: tuple[Lineage, ...]
    optional_criteria: frozenset[str] = frozenset()
    allowed_warning_codes: frozenset[str] = frozenset()
    enrichment_optional: bool = True

    @property
    def required_dimensions(self) -> tuple[str, ...]:
        return (
            "source_attribution",
            "provenance_traceability",
            "temporal_integrity",
            "entity_attribution",
            "evidence_consistency",
        )

    @property
    def required_criteria(self) -> tuple[str, ...]:
        source_specific = (
            ("trusted_syslog_context",)
            if self.mapping_id == "linux_auth.ssh_login_accepted"
            else ()
        )
        return (
            "verified_source",
            "processing_identity",
            "mapping_reference",
            *(name for name in ("time",) if name not in self.optional_criteria),
            "event_and_validation_lineage",
            *(name for name in source_specific if name not in self.optional_criteria),
            *(
                item.target
                for item in self.entities
                if item.target not in self.optional_criteria
            ),
        )

    @property
    def conditional_criteria(self) -> tuple[str, ...]:
        snapshot = (
            ("snapshot_collection_time",)
            if self.mapping_id == "ansible.host_facts"
            else ()
        )
        temporal = tuple(
            name for name in ("time", "trusted_syslog_context")
            if name in self.optional_criteria
        )
        return ("validation_evidence", *snapshot, *temporal)

    @property
    def blocking_severities(self) -> tuple[str, ...]:
        return ("CONFLICT", "INSUFFICIENT_ON_REQUIRED_CRITERIA")


P0_POLICIES: Mapping[str, EvidencePolicy] = MappingProxyType(
    {
        "suricata.flow": EvidencePolicy(
            "suricata.flow",
            "1.1.0",
            "suricata",
            "flow",
            (
                Lineage("src_endpoint.ip", "record#/src_ip", "normalize_ip"),
                Lineage("dst_endpoint.ip", "record#/dest_ip", "normalize_ip"),
            ),
            frozenset({"flow_interval"}),
        ),
        "linux_auth.ssh_login_accepted": EvidencePolicy(
            "linux_auth.ssh_login_accepted",
            "1.2.0",
            "openssh",
            "ssh_login_accepted",
            (
                Lineage("user.name", "record#/user", "to_string"),
                Lineage("src_endpoint.ip", "record#/address", "normalize_ip"),
            ),
            frozenset(),
        ),
        "ansible.host_facts": EvidencePolicy(
            "ansible.host_facts",
            "1.1.1",
            "ansible",
            "host_facts_snapshot",
            (
                Lineage("device.hostname", "record#/hostname", "to_string"),
                Lineage(
                    "device.ip", "record#/default_ipv4/address", "normalize_ip"
                ),
                Lineage(
                    "device.mac",
                    "record#/default_ipv4/macaddress",
                    "normalize_mac",
                ),
            ),
            frozenset({"device.ip", "device.mac"}),
        ),
    }
)


@dataclass(frozen=True, slots=True)
class EvidenceIssue:
    code: str
    message: str
    severity: Literal["INSUFFICIENT", "CONFLICT", "WARNING"]


@dataclass(frozen=True, slots=True)
class CriterionResult:
    dimension: str
    criterion: str
    status: EvidenceQualityStatus
    required: bool
    issues: tuple[EvidenceIssue, ...] = ()
    rule_ids: tuple[str, ...] = ()
    source_refs: tuple[str, ...] = ()
    evidence_refs: tuple[RawReference, ...] = field(default=(), repr=False)


@dataclass(frozen=True, slots=True)
class EvidenceQualityAssessment:
    status: EvidenceQualityStatus
    policy_id: str | None
    policy_version: str | None
    criteria: tuple[CriterionResult, ...]

    @property
    def issues(self) -> tuple[EvidenceIssue, ...]:
        return tuple(issue for criterion in self.criteria for issue in criterion.issues)


_SOURCE = "source_attribution"
_PROVENANCE = "provenance_traceability"
_TIME = "temporal_integrity"
_ENTITY = "entity_attribution"
_CONSISTENCY = "evidence_consistency"
_COMPLETE = frozenset(
    {
        SchemaValidationStatus.VALID,
        SchemaValidationStatus.VALID_WITH_WARNINGS,
        SchemaValidationStatus.INVALID,
    }
)
_DIGEST = re.compile(r"[0-9a-f]{64}")
_CODE = re.compile(r"[A-Z][A-Z0-9_]{0,95}")
_FACT_TIME = "record#/date_time/iso8601"
_SNAPSHOT_TIME = "context#/trusted_time_context/snapshot_time_iso8601"
_SSH_TIME = ("record#/timestamp_text", "context#/trusted_time_context")
_ABSENT = object()


def _missing(code: str, reason: str) -> EvidenceIssue:
    return EvidenceIssue(code, reason, "INSUFFICIENT")


def _conflict(code: str, reason: str) -> EvidenceIssue:
    return EvidenceIssue(code, reason, "CONFLICT")


def _criterion(
    dimension,
    name,
    issues=(),
    *,
    required=True,
    absent=False,
    rules=(),
    refs=(),
    evidence=(),
):
    issues = tuple(issues)
    if any(i.severity == "CONFLICT" for i in issues):
        status = EvidenceQualityStatus.CONFLICT
    elif any(i.severity == "INSUFFICIENT" for i in issues):
        status = EvidenceQualityStatus.INSUFFICIENT
    else:
        status = (
            EvidenceQualityStatus.NOT_ASSESSED
            if absent
            else EvidenceQualityStatus.SATISFIED
        )
    return CriterionResult(
        dimension, name, status, required, issues, rules, refs, evidence
    )


def _text(value) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _references(values) -> bool:
    return bool(values) and all(
        _text(value) or (isinstance(value, dict) and bool(value)) for value in values
    )


def _digest(value) -> bool:
    return isinstance(value, str) and _DIGEST.fullmatch(value) is not None


def _equal_json(left, right) -> bool:
    return EventSnapshot.capture({"value": left}) == EventSnapshot.capture(
        {"value": right}
    )


def _field(event, path: str, *, default=None):
    for segment in path.split("."):
        if not isinstance(event, dict) or segment not in event:
            return default
        event = event[segment]
    return event


def _mapping_refs(unit: EvidenceInput) -> tuple[MappingReference | None, ...]:
    return (
        unit.classification.selected_mapping_ref if unit.classification else None,
        unit.mapping.mapping_ref if unit.mapping else None,
        unit.build.provenance.mapping_ref
        if unit.build and unit.build.provenance
        else None,
        unit.toolkit.mapping_ref,
    )


def _source_criteria(unit: EvidenceInput, policy: EvidencePolicy):
    source, classification = unit.source, unit.classification
    context = source.context if source else None
    fields = (
        "environment_id",
        "source_id",
        "source_type",
        "producer_type",
        "original_event_type",
    )
    issues = [
        _missing(f"{key.upper()}_MISSING", f"Verified SourceContext lacks {key}.")
        for key in fields
        if not _text(getattr(context, key, None))
    ]
    recognized = (
        source is not None
        and not source.attribution_refs
        and _references(source.provenance.raw_refs)
        and any(
            notice.code == "PRODUCER_EVIDENCE_MISSING"
            and notice.kind == "WARNING"
            and _equal_json(list(notice.references), list(source.provenance.raw_refs))
            for notice in source.input_issues
        )
        and context.source_type == {
            "suricata.flow": "eve_json",
            "linux_auth.ssh_login_accepted": "syslog_text",
            "ansible.host_facts": "gathered_facts_json",
        }[policy.mapping_id]
    )
    if not recognized and (not source or not _references(source.attribution_refs)):
        issues.append(
            _missing(
                "SOURCE_EVIDENCE_MISSING",
                "Source attribution requires upstream evidence references.",
            )
        )
    if not classification or classification.status != "CLASSIFIED":
        issues.append(
            _missing(
                "CLASSIFICATION_UNVERIFIED",
                "Classification did not select a verified source mapping.",
            )
        )
    for key, expected in (
        ("producer_type", policy.producer),
        ("original_event_type", policy.event_type),
    ):
        recorded = tuple(
            value
            for value in (
                getattr(context, key, None),
                getattr(classification, key, None),
            )
            if _text(value)
        )
        if any(value != expected for value in recorded):
            issues.append(
                _conflict(
                    f"{key.upper()}_CONFLICT",
                    f"Recorded {key} disagrees with the selected policy.",
                )
            )
        if (
            classification
            and classification.status == "CLASSIFIED"
            and not _text(getattr(classification, key))
        ):
            issues.append(
                _missing(
                    f"CLASSIFIED_{key.upper()}_MISSING", f"Classification lacks {key}."
                )
            )
    return _criterion(
        _SOURCE,
        "verified_source",
        issues,
        evidence=source.attribution_refs if source else (),
    )


def _identity_criteria(unit: EvidenceInput):
    toolkit, build, mapping, source = (
        unit.toolkit,
        unit.build,
        unit.mapping,
        unit.source,
    )
    provenances = (
        mapping.provenance if mapping else None,
        build.provenance if build else None,
        toolkit.provenance,
    )
    issues = []
    if any(item is None for item in provenances) or source is None:
        issues.append(
            _missing(
                "PROVENANCE_MISSING",
                "Source, mapping, build and Toolkit provenance are required.",
            )
        )
    supplied = [
        p
        for p in (*provenances, source.provenance if source else None)
        if p is not None
    ]
    for field_name in ("processing_run_id", "processing_unit_id", "raw_refs"):
        ordered_values = [getattr(p, field_name) for p in supplied]
        check = _references if field_name == "raw_refs" else _text
        present = [value for value in ordered_values if check(value)]
        if not supplied or len(present) != len(supplied):
            issues.append(
                _missing(
                    f"{field_name.upper()}_MISSING", f"Provenance lacks {field_name}."
                )
            )
        if present and any(not _equal_json(value, present[0]) for value in present[1:]):
            issues.append(
                _conflict(
                    f"{field_name.upper()}_CONFLICT",
                    f"Pipeline results disagree on {field_name}.",
                )
            )
    for name in ("environment_id", "source_id"):
        values = [getattr(p, name) for p in provenances if p is not None]
        if source:
            values.append(getattr(source.context, name))
        if not values or not all(_text(value) for value in values):
            issues.append(
                _missing(
                    f"PROVENANCE_{name.upper()}_MISSING", f"Provenance lacks {name}."
                )
            )
        if len({value for value in values if _text(value)}) > 1:
            issues.append(
                _conflict(
                    f"PROVENANCE_{name.upper()}_CONFLICT",
                    f"Pipeline results disagree on {name}.",
                )
            )
    revisions = [
        p.transform_revisions
        for p in provenances
        if p is not None and p.transform_revisions
    ]
    if revisions and any(dict(value) != dict(revisions[0]) for value in revisions[1:]):
        issues.append(
            _conflict(
                "TRANSFORM_REVISION_CONFLICT",
                "Pipeline results disagree on Transform Registry revisions.",
            )
        )
    for error in toolkit.operational_errors:
        p = toolkit.provenance
        if p and any(
            getattr(error, name) is not None
            and getattr(error, name) != getattr(p, name)
            for name in (
                "processing_run_id",
                "processing_unit_id",
                "environment_id",
                "source_id",
            )
        ):
            issues.append(
                _conflict(
                    "OPERATIONAL_UNIT_CONFLICT",
                    "A Toolkit operational error belongs to a different processing unit.",
                )
            )
    return _criterion(_PROVENANCE, "processing_identity", issues)


def _reference_criterion(unit: EvidenceInput):
    refs = _mapping_refs(unit)
    present = tuple(ref for ref in refs if ref is not None)
    issues = []
    if len(present) != len(refs):
        issues.append(
            _missing(
                "MAPPING_REFERENCE_MISSING",
                "Each stage must retain the selected MappingReference.",
            )
        )
    if present:
        first = present[0]
        if any(ref != first for ref in present[1:]):
            issues.append(
                _conflict(
                    "MAPPING_REFERENCE_CONFLICT",
                    "Pipeline stages disagree on the complete MappingReference.",
                )
            )
        if any(
            not _text(ref.mapping_version)
            or not _text(ref.mapping_id)
            or not _digest(ref.config_sha256)
            for ref in present
        ):
            issues.append(
                _missing(
                    "CONFIG_IDENTITY_MISSING",
                    "Mapping ID, version and SHA-256 configuration digest are required.",
                )
            )
        if (
            len({ref.config_sha256 for ref in present if _digest(ref.config_sha256)})
            > 1
        ):
            issues.append(
                _conflict(
                    "CONFIG_DIGEST_CONFLICT",
                    "The stages carry different configuration digests.",
                )
            )
        if not _text(unit.toolkit.schema_version) or any(
            not _text(ref.schema_version) for ref in present
        ):
            issues.append(
                _missing(
                    "SCHEMA_VERSION_MISSING",
                    "The mapping and Toolkit evidence require a pinned schema version.",
                )
            )
        if any(
            _text(ref.schema_version) and ref.schema_version != SCHEMA_VERSION
            for ref in present
        ) or (
            _text(unit.toolkit.schema_version)
            and unit.toolkit.schema_version != SCHEMA_VERSION
        ):
            issues.append(
                _conflict(
                    "SCHEMA_VERSION_CONFLICT",
                    "The Toolkit and mapping must reference the pinned schema version.",
                )
            )
        if (
            unit.classification
            and _text(unit.classification.mapping_version)
            and unit.classification.mapping_version != first.mapping_version
        ):
            issues.append(
                _conflict(
                    "MAPPING_VERSION_CONFLICT",
                    "Classification disagrees with the selected mapping version.",
                )
            )
    return _criterion(_PROVENANCE, "mapping_reference", issues)


def _validation_criterion(toolkit: ToolkitProcessingResult):
    validation, final = toolkit.validation, toolkit.final
    report = validation.report_reference
    complete = validation.status in _COMPLETE
    issues = []
    if complete and not _digest(validation.payload_sha256):
        issues.append(
            _missing(
                "VALIDATION_HASH_MISSING",
                "Completed validation requires a payload SHA-256.",
            )
        )
    if (
        final is not None
        and _digest(validation.payload_sha256)
        and final.sha256 != validation.payload_sha256
    ):
        issues.append(
            _conflict(
                "VALIDATION_PAYLOAD_CONFLICT",
                "The validation digest differs from the exact final Candidate Event.",
            )
        )
    if complete:
        if not _text(toolkit.toolkit_version) or not _digest(toolkit.schema_sha256):
            issues.append(
                _missing(
                    "VALIDATOR_IDENTITY_MISSING",
                    "Completed validation requires Toolkit version and schema digest.",
                )
            )
        elif (
            toolkit.toolkit_version != TOOLKIT_VERSION
            or toolkit.schema_sha256 != SCHEMA_SHA256
        ):
            issues.append(
                _conflict(
                    "VALIDATOR_IDENTITY_CONFLICT",
                    "Validation evidence does not identify the pinned Toolkit and schema.",
                )
            )
    if report is None or not _text(report.reference):
        if complete:
            issues.append(
                _missing(
                    "REPORT_REFERENCE_MISSING",
                    "Completed validation requires a report reference.",
                )
            )
    else:
        if (
            not _digest(report.sha256)
            or not _digest(report.input_sha256)
            or not report.report_json
            or not _text(validation.correlation_id)
        ):
            issues.append(
                _missing(
                    "REPORT_INTEGRITY_MISSING",
                    "The report requires integrity digests, contents and a correlation ID.",
                )
            )
        else:
            if sha256(report.report_json).hexdigest() != report.sha256:
                issues.append(
                    _conflict(
                        "REPORT_DIGEST_CONFLICT",
                        "Report bytes differ from their recorded SHA-256.",
                    )
                )
            if (
                report.input_sha256 != validation.payload_sha256
                or report.correlation_id != validation.correlation_id
            ):
                issues.append(
                    _conflict(
                        "REPORT_CORRELATION_CONFLICT",
                        "The report refers to a different validation input or unit.",
                    )
                )
            if complete:
                try:
                    parsed = parse_report(report.report_json)
                except ValueError:
                    issues.append(
                        _conflict(
                            "REPORT_CONTENT_CONFLICT",
                            "Recorded validation report cannot be read as Toolkit evidence.",
                        )
                    )
                else:
                    if (
                        parsed.validation_status != validation.status
                        or parsed.findings != validation.findings
                        or parsed.issues != validation.toolkit_issues
                    ):
                        issues.append(
                            _conflict(
                                "REPORT_CONTENT_CONFLICT",
                                "Recorded findings disagree with the Toolkit result.",
                            )
                        )
                    execution = validation.execution
                    if execution is None:
                        issues.append(
                            _missing(
                                "VALIDATION_EXECUTION_MISSING",
                                "Completed validation requires its CLI execution reference.",
                            )
                        )
                    else:
                        run, _, unit = validation.correlation_id.partition("/")
                        input_path = (
                            Path(execution.working_directory) / "input" / f"{unit}.json"
                        )
                        if (
                            run != execution.run_id
                            or not re.fullmatch(r"unit-[0-9]{6,}", unit)
                            or Path(parsed.event_source) != input_path
                        ):
                            issues.append(
                                _conflict(
                                    "REPORT_RUN_CONFLICT",
                                    "The report source does not match the recorded validation run and unit.",
                                )
                            )
    return _criterion(
        _PROVENANCE,
        "validation_evidence",
        issues,
        absent=not complete and report is None,
        required=complete,
        evidence=(report.reference,) if report and _text(report.reference) else (),
    )


def _event_consistency(unit: EvidenceInput, final):
    toolkit, build = unit.toolkit, unit.build
    issues = []
    if final is None:
        issues.append(
            _missing("FINAL_EVENT_MISSING", "A final Candidate Event is required.")
        )
    ref = toolkit.mapping_ref
    if final is not None and ref:
        fields = (
            ("class_uid", ref.class_uid),
            ("activity_id", ref.activity_id),
            ("type_uid", ref.type_uid),
            ("metadata.version", ref.schema_version),
        )
        for path, expected in fields:
            value = _field(final, path)
            if value is None:
                issues.append(
                    _missing("EVENT_METADATA_MISSING", f"Final event lacks {path}.")
                )
            elif not _equal_json(value, expected):
                issues.append(
                    _conflict(
                        "EVENT_METADATA_CONFLICT",
                        f"Final event {path} disagrees with MappingReference.",
                    )
                )
    if build and build.candidate_event is not None:
        if toolkit.original is None:
            issues.append(
                _missing(
                    "ORIGINAL_PAYLOAD_MISSING",
                    "The Toolkit result lacks its original Candidate Event.",
                )
            )
        else:
            try:
                original = EventSnapshot.capture(build.candidate_event)
            except (ValueError, TypeError, RecursionError):
                issues.append(
                    _missing(
                        "BUILD_PAYLOAD_UNREADABLE",
                        "The associated build result lacks a usable Candidate Event.",
                    )
                )
            else:
                if original != toolkit.original:
                    issues.append(
                        _conflict(
                            "BUILD_PAYLOAD_CONFLICT",
                            "The Toolkit original differs from the associated build result.",
                        )
                    )
    enrichment = toolkit.enrichment
    if final is not None and enrichment.status == "ENRICHED":
        execution = toolkit.validation.execution
        complete = toolkit.validation.status in _COMPLETE
        if (
            enrichment.output is None
            or enrichment.validation is None
            or (
                complete
                and (execution is None or toolkit.validation.correlation_id is None)
            )
        ):
            issues.append(
                _missing(
                    "POST_ENRICHMENT_EVIDENCE_MISSING",
                    "An enriched event requires independent validation evidence.",
                )
            )
        elif (
            enrichment.output != toolkit.final
            or enrichment.validation != toolkit.validation
            or (
                execution is not None
                and execution.stage != "post_enrichment_validation"
            )
            or (
                toolkit.validation.correlation_id is not None
                and toolkit.validation.correlation_id
                == toolkit.original_validation.correlation_id
            )
        ):
            issues.append(
                _conflict(
                    "ENRICHED_PAYLOAD_CONFLICT",
                    "The selected enriched payload lacks matching independent validation.",
                )
            )
        if build and build.candidate_event is not None:
            before = {
                k: v for k, v in build.candidate_event.items() if k != "observables"
            }
            after = {k: v for k, v in final.items() if k != "observables"}
            if not _equal_json(before, after):
                issues.append(
                    _conflict(
                        "ENRICHMENT_CONTENT_CONFLICT",
                        "Enriched data disagrees with the original non-observable fields.",
                    )
                )
    elif final is not None and (
        toolkit.original != toolkit.final
        or toolkit.original_validation != toolkit.validation
    ):
        issues.append(
            _conflict(
                "ORIGINAL_PAYLOAD_CONFLICT",
                "An unchanged or failed enrichment must retain the original payload and validation.",
            )
        )
    return _criterion(_CONSISTENCY, "event_and_validation_lineage", issues)


def _staged_consistency(unit: EvidenceInput, event):
    mismatches = []
    for write in unit.mapping.staged_writes:
        value = _field(event, write.target_path, default=_ABSENT)
        if value is _ABSENT or not _equal_json(value, write.value):
            mismatches.append(write)
    issues = tuple(
        _conflict(
            "STAGED_VALUE_CONFLICT",
            f"The final event disagrees with the staged write for {w.target_path}.",
        )
        for w in mismatches
    )
    return _criterion(
        _CONSISTENCY,
        "staged_writes",
        issues,
        rules=tuple(w.rule_id for w in mismatches),
        refs=tuple(ref for w in mismatches for ref in w.source_refs),
    )


def _lineage(
    unit, event, dimension, target, chain, refs, *, optional=False, choose=False
):
    value = _field(event, target)
    writes = (
        tuple(w for w in unit.mapping.staged_writes if w.target_path == target)
        if unit.mapping
        else ()
    )
    issues = []
    selected = ()
    rules = tuple(write.rule_id for write in writes)
    if len(writes) > 1:
        issues.append(
            _conflict(
                "STAGED_LINEAGE_CONFLICT", f"Multiple staged writes supply {target}."
            )
        )
    elif not writes or value is None:
        if not optional or writes or value is not None:
            issues.append(
                _missing(
                    "FIELD_LINEAGE_MISSING",
                    f"Staged value and trace are required for {target}.",
                )
            )
    else:
        write = writes[0]
        if not _equal_json(value, write.value):
            issues.append(
                _conflict(
                    "STAGED_VALUE_CONFLICT",
                    f"The event value for {target} differs from the staged write.",
                )
            )
        transforms = write.transform_provenance
        traces = tuple(
            t
            for t in unit.mapping.rule_trace
            if t.rule_id == write.rule_id
            and target in t.targets
            and t.outcome == "STAGED"
            and t.item_index is None
        )
        revisions = (
            dict(unit.mapping.provenance.transform_revisions)
            if unit.mapping.provenance
            else {}
        )
        traced = (
            traces
            and traces[0].transform_status is TransformStatus.SUCCESS
            and traces[0].provenance == transforms
            and all(ref in traces[0].source_refs for ref in refs)
        )
        expected_steps = tuple(enumerate(chain))
        if (
            write.source_refs == refs
            and len(traces) == 1
            and traced
            and tuple((p.step, p.transform_id) for p in transforms) == expected_steps
        ):
            first = transforms[0]
            if (
                choose
                and first.source_ref in refs
                and first.input_position == refs.index(first.source_ref)
                and all(p.source_ref == first.source_ref for p in transforms[1:])
            ):
                selected = (first.source_ref,)
            elif not choose and (
                len(refs) > 1
                or (first.source_ref == refs[0] and first.input_position == 0)
            ):
                selected = refs
            if any(
                p.transform_id in revisions and revisions[p.transform_id] != p.revision
                for p in transforms
            ):
                issues.append(
                    _conflict(
                        "FIELD_REVISION_CONFLICT",
                        f"Transform revision disagrees with provenance for {target}.",
                    )
                )
        if not selected:
            issues.append(
                _missing(
                    "FIELD_LINEAGE_MISSING",
                    f"Successful mapping provenance for {target} is missing or unverified.",
                )
            )
    return _criterion(
        dimension,
        target,
        issues,
        required=not optional,
        absent=not writes and value is None,
        rules=rules,
        refs=selected or refs,
    )


def _time_attestation(unit, *, snapshot=False):
    source = unit.source
    context = source.context.trusted_time_context if source else None
    evidence = source.time if source else None
    issues = []
    if context is None:
        issues.append(
            _missing("TIME_CONTEXT_MISSING", "Trusted time context was not supplied.")
        )
    elif snapshot:
        if not _text(context.snapshot_time_iso8601):
            issues.append(
                _missing(
                    "SNAPSHOT_TIME_MISSING",
                    "The timestamp for the selected snapshot is missing.",
                )
            )
    else:
        if type(context.year) is not int or not 1 <= context.year <= 9999:
            issues.append(
                _missing(
                    "TRUSTED_YEAR_MISSING",
                    "The applicable trusted syslog year is required.",
                )
            )
        offset, zone = _text(context.utc_offset), _text(context.iana_zone)
        if offset and zone:
            issues.append(
                _conflict(
                    "TIMEZONE_CONFLICT",
                    "Trusted context supplies both a UTC offset and an IANA zone.",
                )
            )
        elif not (offset or zone):
            issues.append(
                _missing(
                    "TRUSTED_TIMEZONE_MISSING",
                    "An accepted UTC offset or IANA timezone is required.",
                )
            )
        if (
            evidence
            and evidence.ambiguous_local_time
            and (not zone or context.fold not in (0, 1))
        ):
            issues.append(
                _missing(
                    "TRUSTED_FOLD_MISSING",
                    "The repeated local time requires a trusted fold.",
                )
            )
        elif (
            zone
            and context.fold is not None
            and (not evidence or not _references(evidence.fold_references))
        ):
            issues.append(
                _missing(
                    "TRUSTED_FOLD_MISSING",
                    "The supplied fold requires an upstream evidence reference.",
                )
            )
    origins = (
        {"collection_system"}
        if snapshot
        else {"adapter", "parser", "manifest", "collection_system", "ingestion_metadata"}
    )
    if (
        not evidence
        or evidence.origin not in origins
        or not _references(evidence.references)
    ):
        issues.append(
            _missing(
                "UNATTESTED_SNAPSHOT" if snapshot else "UNATTESTED_SYSLOG_TIME",
                "The time context requires a reference from an accepted upstream source.",
            )
        )
    if evidence and context:
        names = (
            ("snapshot_time_iso8601",)
            if snapshot
            else ("year", "utc_offset", "iana_zone", "fold")
        )
        for name in names:
            applied, attested = getattr(context, name), getattr(evidence.context, name)
            if applied is None:
                continue
            if attested is None:
                issues.append(
                    _missing(
                        "TIME_ATTESTATION_INCOMPLETE",
                        f"Upstream time evidence does not attest {name}.",
                    )
                )
            elif not _equal_json(applied, attested):
                issues.append(
                    _conflict(
                        "TIME_ATTESTATION_CONFLICT",
                        f"Applied time context and upstream evidence disagree on {name}.",
                    )
                )
    return _criterion(
        _TIME,
        "snapshot_collection_time" if snapshot else "trusted_syslog_context",
        issues,
        refs=(_SNAPSHOT_TIME,) if snapshot else (_SSH_TIME[1],),
        evidence=(*evidence.references, *evidence.fold_references) if evidence else (),
    )


def _temporal(unit, event, policy):
    if policy.mapping_id == "suricata.flow":
        yield _lineage(
            unit, event, _TIME, "time", ("iso_to_epoch_ms",), ("record#/timestamp",)
        )
        start, end = _field(event, "start_time"), _field(event, "end_time")
        check = ()
        if type(start) is int and type(end) is int and start > end:
            check = (
                _conflict(
                    "FLOW_INTERVAL_CONFLICT", "Flow start time follows end time."
                ),
            )
        yield _criterion(
            _TIME,
            "flow_interval",
            check,
            required="flow_interval" not in policy.optional_criteria,
            absent=start is None or end is None,
        )
    elif policy.mapping_id == "linux_auth.ssh_login_accepted":
        yield _lineage(unit, event, _TIME, "time", ("syslog_to_epoch_ms",), _SSH_TIME)
        yield _time_attestation(unit)
        for issue in unit.mapping.mapping_issues if unit.mapping else ():
            if issue.code == "TIME_CONTEXT_CONFLICT":
                item = _conflict(
                    issue.code, "Mapping detected contradictory trusted time inputs."
                )
            elif issue.code == "AMBIGUOUS_LOCAL_TIME":
                item = _missing(
                    issue.code,
                    "Mapping could not resolve repeated local time without a trusted fold.",
                )
            else:
                continue
            yield _criterion(
                _TIME,
                "syslog_mapping_evidence",
                (item,),
                rules=(issue.rule_id,) if issue.rule_id else (),
                refs=_SSH_TIME,
            )
    else:
        lineage = _lineage(
            unit,
            event,
            _TIME,
            "time",
            ("coalesce", "iso_to_epoch_ms"),
            (_FACT_TIME, _SNAPSHOT_TIME),
            choose=True,
        )
        yield lineage
        if lineage.source_refs == (_SNAPSHOT_TIME,):
            yield _time_attestation(unit, snapshot=True)
        elif unit.mapping and any(
            issue.target_path == "time"
            and issue.code in {"INPUT_MISSING", "INPUT_NULL"}
            for issue in unit.mapping.mapping_issues
        ):
            yield _criterion(
                _TIME,
                "snapshot_time_sources",
                (
                    _missing(
                        "SNAPSHOT_TIME_UNAVAILABLE",
                        "Neither timestamp source produced a usable time for this snapshot.",
                    ),
                ),
                refs=(_FACT_TIME, _SNAPSHOT_TIME),
            )


class EvidenceQualityEngine:
    def __init__(self, policies: Mapping[str, EvidencePolicy] = P0_POLICIES):
        if any(
            key not in P0_POLICIES or key != policy.mapping_id
            for key, policy in policies.items()
        ):
            raise ValueError("Only the three P0 mapping policies are supported")
        self.policies = MappingProxyType(dict(policies))

    def policy_for(self, unit: EvidenceInput) -> EvidencePolicy | None:
        ref = next((r for r in _mapping_refs(unit) if r is not None), None)
        return self.policies.get(ref.mapping_id) if ref else None

    def assess(self, unit: EvidenceInput) -> EvidenceQualityAssessment:
        policy = self.policy_for(unit)
        if policy is None:
            criterion = _criterion(
                _CONSISTENCY,
                "applicable_policy",
                (
                    EvidenceIssue(
                        "UNKNOWN_EVIDENCE_POLICY",
                        "No supported P0 policy applies to the selected mapping.",
                        "WARNING",
                    ),
                ),
                absent=True,
            )
            ref = next((r for r in _mapping_refs(unit) if r is not None), None)
            return EvidenceQualityAssessment(
                EvidenceQualityStatus.NOT_ASSESSED,
                ref.mapping_id if ref else None,
                None,
                (criterion,),
            )
        try:
            event = unit.toolkit.final_candidate_event
        except ValueError:
            event = None
        criteria = [
            _source_criteria(unit, policy),
            _identity_criteria(unit),
            _reference_criterion(unit),
            _validation_criterion(unit.toolkit),
            *_temporal(unit, event, policy),
            *(
                _lineage(
                    unit,
                    event,
                    _ENTITY,
                    s.target,
                    (s.transform,),
                    (s.source_ref,),
                    optional=s.target in policy.optional_criteria,
                )
                for s in policy.entities
            ),
            _event_consistency(unit, event),
        ]
        if event is not None and unit.mapping:
            criteria.append(_staged_consistency(unit, event))
        for notice in unit.source.input_issues if unit.source else ():
            code = (
                notice.code
                if _CODE.fullmatch(notice.code)
                else "UPSTREAM_EVIDENCE_ISSUE"
            )
            item = EvidenceIssue(
                code, "Adapter or Parser reported an input evidence issue.", notice.kind
            )
            criteria.append(
                _criterion(
                    _CONSISTENCY,
                    "upstream_input_evidence",
                    (item,),
                    evidence=notice.references,
                )
            )
        if any(c.status is EvidenceQualityStatus.CONFLICT for c in criteria):
            status = EvidenceQualityStatus.CONFLICT
        elif any(
            c.required and c.status is EvidenceQualityStatus.INSUFFICIENT
            for c in criteria
        ):
            status = EvidenceQualityStatus.INSUFFICIENT
        else:
            status = EvidenceQualityStatus.SATISFIED
        return EvidenceQualityAssessment(
            status, policy.mapping_id, policy.version, tuple(criteria)
        )


# Legacy evidence policies above are retained for historical callers and reports.
# Normalization uses only these mapping-independent technical integrity checks.
TECHNICAL_POLICY_ID = "technical-integrity"
TECHNICAL_POLICY_VERSION = "1.0.0"


def assess_technical_integrity(unit: EvidenceInput) -> EvidenceQualityAssessment:
    """Check the handoff, not the investigative usefulness of a record.

    The historical assessment envelope is kept for storage/API compatibility.
    NOT_ASSESSED explicitly means no investigative quality score was assigned.
    """
    source, classification = unit.source, unit.classification
    context = source.context if source else None
    issues = []
    for name in ("environment_id", "source_id", "source_type", "producer_type", "original_event_type"):
        if not _text(getattr(context, name, None)):
            issues.append(_missing(f"{name.upper()}_MISSING", f"Source context lacks {name}."))
    for name in ("producer_type", "original_event_type"):
        if classification is None or not _text(getattr(classification, name, None)):
            issues.append(_missing(f"CLASSIFIED_{name.upper()}_MISSING", f"Classification lacks {name}."))
        elif getattr(context, name, None) != getattr(classification, name):
            issues.append(_conflict(f"{name.upper()}_CONFLICT", f"Classification and source context disagree on {name}."))
    if source is not None:
        time = source.time
        if (time.context if time else None) != source.context.trusted_time_context or (time is not None and not _references(time.references)):
            issues.append(_conflict("TIME_EVIDENCE_MISMATCH", "Applied time context disagrees with upstream evidence."))
        for notice in source.input_issues:
            code = notice.code if _CODE.fullmatch(notice.code) else "UPSTREAM_EVIDENCE_ISSUE"
            # Only an actual contradiction blocks; missing optional context is diagnostic.
            issues.append(EvidenceIssue(code, "Upstream processing reported a diagnostic.", "CONFLICT" if notice.kind == "CONFLICT" else "WARNING"))
    try:
        event = unit.toolkit.final_candidate_event
    except ValueError:
        event = None
    criteria = [
        _criterion(_SOURCE, "source_consistency", issues),
        _identity_criteria(unit),
        _reference_criterion(unit),
        _validation_criterion(unit.toolkit),
        _event_consistency(unit, event),
    ]
    if event is not None:
        time = event.get("time")
        temporal = []
        if type(time) is not int or not -(2**63) <= time < 2**63:
            temporal.append(_missing("EVENT_TIME_REQUIRED", "FIX.04 requires an integer event timestamp."))
        start, end = event.get("start_time"), event.get("end_time")
        if type(start) is int and type(end) is int and start > end:
            temporal.append(_conflict("FLOW_INTERVAL_CONFLICT", "Event start time follows end time."))
        criteria.append(_criterion(_TIME, "internal_time_contract", temporal))
        if unit.mapping is not None:
            criteria.append(_staged_consistency(unit, event))
            # Check actual writes and their corresponding traces, independent of
            # producer, mapping ID, class and investigative completeness.
            mapping = unit.mapping
            traces = tuple(t for t in mapping.rule_trace if t.outcome == "STAGED" and t.item_index is None)
            writes = mapping.staged_writes
            # Unmapped allowlist traces are separate from normalized field writes.
            expected_pairs = {(w.rule_id, w.target_path) for w in writes}
            unmapped_ids = {u.rule_id for u in mapping.unmapped_entries}
            actual_pairs = {(t.rule_id, target) for t in traces if t.rule_id not in unmapped_ids for target in t.targets}
            trace_issues = []
            if expected_pairs != actual_pairs or len(expected_pairs) != len(writes):
                trace_issues.append(_conflict("FIELD_LINEAGE_MISSING", "Staged writes and successful rule traces disagree."))
            for w in writes:
                matching = [t for t in traces if t.rule_id == w.rule_id and w.target_path in t.targets]
                if len(matching) != 1 or matching[0].provenance != w.transform_provenance or not set(w.source_refs).issubset(matching[0].source_refs):
                    trace_issues.append(_conflict("FIELD_LINEAGE_MISSING", f"Invalid trace for {w.target_path}."))
                if any(dict(mapping.provenance.transform_revisions).get(p.transform_id) != p.revision for p in w.transform_provenance):
                    trace_issues.append(_conflict("FIELD_REVISION_CONFLICT", f"Transform revision differs for {w.target_path}."))
            criteria.append(_criterion(_PROVENANCE, "staged_rule_trace", trace_issues))
            for w in writes:
                if w.target_path == "time":
                    if any(p.transform_id == "syslog_to_epoch_ms" for p in w.transform_provenance):
                        criteria.append(_time_attestation(unit))
                    if any(p.source_ref == _SNAPSHOT_TIME for p in w.transform_provenance):
                        criteria.append(_time_attestation(unit, snapshot=True))
    return EvidenceQualityAssessment(EvidenceQualityStatus.NOT_ASSESSED, TECHNICAL_POLICY_ID, TECHNICAL_POLICY_VERSION, tuple(criteria))
