"""Persist the validated snapshot and its evidence as one SQLite transaction."""

import json
import re
from datetime import UTC, datetime
from hashlib import sha256
from uuid import NAMESPACE_URL, UUID, uuid5

from soc_graphrag.cdm_core.mapping_engine.evidence_quality import (
    TECHNICAL_POLICY_ID, TECHNICAL_POLICY_VERSION, EvidenceQualityStatus,
)
from soc_graphrag.cdm_core.mapping_engine.processing_decision import (
    DECISION_POLICY_VERSION, ProcessingStatus, schema_report_acceptable,
)
from soc_graphrag.cdm_core.mapping_engine.toolkit_reports import (
    ReportError,
    parse_report,
    read_json_object,
)

from ..normalization.source_adapter.json_pointer import (
    InvalidJsonPointer,
    parse_pointer,
)
from ..normalization.validation import ValidationGateResult
from .models import (
    GraphHandoffPage,
    NormalizedEvent,
    NormalizedIntegrityError,
    NormalizedRawReference,
    PersistenceResult,
    PersistenceStatus,
)
from .repository import NormalizedEventRepository

_EVENT_NAMESPACE = uuid5(NAMESPACE_URL, "urn:soc-graphrag:normalized-event:v1")
_HEX_DIGEST = re.compile(r"[0-9a-f]{64}")


def _uuid(value: str) -> UUID:
    try:
        parsed = UUID(value)
        if parsed.version == 4 and str(parsed) == value:
            return parsed
    except (ValueError, AttributeError, TypeError):
        pass
    raise NormalizedIntegrityError("Expected a canonical UUIDv4 in provenance")


def _reference_rows(
    raw_refs: tuple, environment_id: UUID, source_id: UUID
) -> tuple[NormalizedRawReference, ...]:
    if not raw_refs:
        raise NormalizedIntegrityError("READY decision requires raw references")

    rows = []
    for ordinal, ref in enumerate(raw_refs):
        if (
            not isinstance(ref, dict)
            or ref.get("kind") != "cdm.raw.record.v1"
            or not isinstance(ref.get("sha256"), str)
            or not _HEX_DIGEST.fullmatch(ref["sha256"])
            or not isinstance(ref.get("adaptation_pointer"), str)
        ):
            raise NormalizedIntegrityError("Unsupported or malformed raw reference")
        if (ref.get("environment_id"), ref.get("source_id")) != (
            str(environment_id),
            str(source_id),
        ):
            raise NormalizedIntegrityError("Raw reference scope differs from the event")
        try:
            parse_pointer(ref["adaptation_pointer"])
            encoded = json.dumps(
                ref, allow_nan=False, ensure_ascii=True, sort_keys=True
            )
        except (InvalidJsonPointer, TypeError, ValueError, RecursionError):
            raise NormalizedIntegrityError("Invalid raw reference content") from None
        rows.append(
            NormalizedRawReference(_uuid(ref.get("raw_record_id")), ordinal, encoded)
        )
    return tuple(rows)


class NormalizedStorageService:
    def __init__(self, repository: NormalizedEventRepository) -> None:
        self._repository = repository

    def get_event(self, event_id: UUID) -> NormalizedEvent | None:
        return self._repository.get_event(event_id)

    def list_raw_references(self, event_id: UUID) -> tuple[NormalizedRawReference, ...]:
        return self._repository.list_raw_references(event_id)

    def read_graph_events(
        self,
        environment_id: UUID,
        *,
        source_id: UUID | None = None,
        limit: int = 50,
        after_event_id: UUID | None = None,
    ) -> GraphHandoffPage:
        """Read the next page within the same scope of a fixed eligible set."""
        return self._repository.read_graph_events(
            environment_id,
            source_id=source_id,
            limit=limit,
            after_event_id=after_event_id,
        )

    def persist(self, validated: ValidationGateResult) -> PersistenceResult:
        processing_status = validated.processing_status
        decision = validated.decision
        if (
            decision is None
            or processing_status is not ProcessingStatus.READY
            or not validated.eligible_for_normalized_storage
        ):
            return PersistenceResult(PersistenceStatus.SKIPPED, processing_status)

        toolkit = decision.toolkit_result
        report = decision.toolkit_report_reference
        provenance = decision.provenance
        mapping = decision.mapping_ref
        quality = decision.evidence_quality
        if (
            toolkit.final is None
            or report is None
            or provenance is None
            or provenance != validated.build.provenance
            or mapping is None
            or mapping.schema_version != toolkit.schema_version
            or toolkit.schema_version != validated.build.mapping.schema_version
            or toolkit.schema_sha256 != validated.build.mapping.schema_sha256
            or not toolkit.toolkit_version
            or quality.policy_id != TECHNICAL_POLICY_ID
            or quality.policy_version != TECHNICAL_POLICY_VERSION
            or quality.status is not EvidenceQualityStatus.NOT_ASSESSED
            or decision.decision_policy_version != DECISION_POLICY_VERSION
            or decision.blocking_issues
        ):
            raise NormalizedIntegrityError(
                "READY decision has incomplete or inconsistent evidence"
            )
        payload = toolkit.final.json_bytes
        digest = sha256(payload).hexdigest()
        if (
            digest != decision.validation_payload_sha256
            or digest != report.input_sha256
            or sha256(report.report_json).hexdigest() != report.sha256
            or not report.correlation_id
            or report.correlation_id != toolkit.validation.correlation_id
        ):
            raise NormalizedIntegrityError(
                "Validated payload or report integrity check failed"
            )

        try:
            parsed = read_json_object(payload)
            parsed_report = parse_report(report.report_json)
            validation_status = parsed_report.validation_status
        except ReportError:
            raise NormalizedIntegrityError(
                "Invalid validated payload or report JSON"
            ) from None
        if validation_status != decision.schema_validation_status:
            raise NormalizedIntegrityError(
                "Validation report status differs from the READY decision"
            )

        if not schema_report_acceptable(validation_status, parsed_report.findings, parsed):
            raise NormalizedIntegrityError(
                "Validation report is not eligible under the internal CDM policy"
            )
        class_uid, event_time = parsed.get("class_uid"), parsed.get("time")
        if (
            type(class_uid) is not int
            or not 0 < class_uid < 2**63
            or class_uid != mapping.class_uid
            or type(event_time) is not int
            or not -(2**63) <= event_time < 2**63
        ):
            raise NormalizedIntegrityError("Invalid CDM class or event time")

        environment_id = _uuid(provenance.environment_id)
        source_id = _uuid(provenance.source_id)
        raw_refs = _reference_rows(provenance.raw_refs, environment_id, source_id)
        identity = json.dumps(
            [
                str(environment_id),
                str(source_id),
                provenance.processing_run_id,
                provenance.processing_unit_id,
            ],
            separators=(",", ":"),
        )
        event = NormalizedEvent(
            event_id=uuid5(_EVENT_NAMESPACE, identity),
            processing_run_id=provenance.processing_run_id,
            processing_unit_id=provenance.processing_unit_id,
            environment_id=environment_id,
            source_id=source_id,
            class_uid=class_uid,
            event_time=event_time,
            payload_json=payload.decode("utf-8"),
            payload_sha256=digest,
            mapping_ref=mapping,
            schema_version=toolkit.schema_version,
            schema_compile_version=validated.build.mapping.schema_compile_version,
            schema_sha256=toolkit.schema_sha256,
            transform_revisions=provenance.transform_revisions,
            validation_report=report.report_json,
            validation_report_sha256=report.sha256,
            validation_correlation_id=report.correlation_id,
            validation_status=validation_status.value,
            toolkit_version=toolkit.toolkit_version,
            evidence_quality_status=quality.status.value,
            evidence_policy_id=quality.policy_id,
            evidence_policy_version=quality.policy_version,
            decision_policy_version=decision.decision_policy_version,
            graph_eligible=decision.eligible_for_primary_knowledge_graph,
            stored_at=datetime.now(UTC),
        )
        status, stored = self._repository.store(event, raw_refs)
        return PersistenceResult(status, processing_status, stored)
