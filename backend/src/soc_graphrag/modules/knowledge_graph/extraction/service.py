"""Extract supported occurrences from an immutable normalized handoff."""

from datetime import UTC, datetime, timedelta
from hashlib import sha256
from uuid import UUID

from soc_graphrag.cdm_core.contracts import MappingReference
from soc_graphrag.cdm_core.mapping_engine.toolkit_reports import (
    ReportError,
    read_json_object,
)
from soc_graphrag.cdm_core.resources import (
    SCHEMA_COMPILE_VERSION,
    SCHEMA_SHA256,
    SCHEMA_VERSION,
)

from ...normalization.source_adapter.json_pointer import (
    InvalidJsonPointer,
    parse_pointer,
    resolve_pointer,
)
from ...normalized_storage.models import (
    GraphHandoffItem,
    NormalizedEvent,
    NormalizedRawReference,
)
from ..schema import GraphSchemaError, normalized_record_id
from .models import (
    DiagnosticCode,
    ExtractionDiagnostic,
    ExtractionResult,
    ExtractionStatus,
    SchemaReference,
)
from .profiles import select_profile

_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


def _invalid(
    code: DiagnosticCode, path: str | None = None, **provenance
) -> ExtractionResult:
    return ExtractionResult(
        ExtractionStatus.INVALID_INPUT,
        diagnostics=(ExtractionDiagnostic(code, path),),
        **provenance,
    )


def _scope_uuid(value: object) -> bool:
    return isinstance(value, UUID) and value.version == 4


def _digest(value: object) -> bool:
    return (
        isinstance(value, str)
        and len(value) == 64
        and all(char in "0123456789abcdef" for char in value)
    )


def _valid_reference(ref: MappingReference, event: NormalizedEvent) -> bool:
    return (
        isinstance(ref, MappingReference)
        and all(
            isinstance(value, str) and bool(value) and value.strip() == value
            for value in (ref.mapping_id, ref.mapping_version)
        )
        and type(ref.config_format_version) is int
        and ref.config_format_version == 1
        and ref.schema_version == event.schema_version
        and _digest(ref.config_sha256)
        and type(event.class_uid) is int
        and all(
            type(value) is int
            for value in (ref.class_uid, ref.activity_id, ref.type_uid)
        )
        and ref.class_uid == event.class_uid
        and ref.class_uid > 0
        and 0 <= ref.activity_id <= 99
        and ref.type_uid == ref.class_uid * 100 + ref.activity_id
    )


def _valid_raw_references(handoff: GraphHandoffItem) -> bool:
    event = handoff.event
    if not isinstance(handoff.raw_references, tuple) or not handoff.raw_references:
        return False
    for ordinal, link in enumerate(handoff.raw_references):
        if (
            not isinstance(link, NormalizedRawReference)
            or not _scope_uuid(link.raw_record_id)
            or type(link.ordinal) is not int
            or link.ordinal != ordinal
            or not isinstance(link.reference_json, str)
        ):
            return False
        try:
            reference = read_json_object(link.reference_json.encode("utf-8"))
            pointer = reference.get("adaptation_pointer")
            if not isinstance(pointer, str):
                return False
            parse_pointer(pointer)
        except (ReportError, UnicodeEncodeError, InvalidJsonPointer):
            return False
        if (
            reference.get("kind") != "cdm.raw.record.v1"
            or reference.get("raw_record_id") != str(link.raw_record_id)
            or reference.get("environment_id") != str(event.environment_id)
            or reference.get("source_id") != str(event.source_id)
            or not _digest(reference.get("sha256"))
        ):
            return False
    return True


def extract_entities(handoff: GraphHandoffItem) -> ExtractionResult:
    """Extract deterministic candidates and observation data without a storage dependency."""
    if not isinstance(handoff, GraphHandoffItem) or not isinstance(
        handoff.event, NormalizedEvent
    ):
        return _invalid(DiagnosticCode.INVALID_RECORD_IDENTITY)
    event = handoff.event
    if event.graph_eligible is not True:
        return _invalid(DiagnosticCode.GRAPH_INELIGIBLE)
    try:
        record_id = normalized_record_id(event)
    except GraphSchemaError:
        return _invalid(DiagnosticCode.INVALID_RECORD_IDENTITY)
    if not isinstance(event.event_id, UUID) or not all(
        isinstance(value, str) and bool(value.strip())
        for value in (event.processing_run_id, event.processing_unit_id)
    ):
        return _invalid(DiagnosticCode.INVALID_RECORD_IDENTITY)
    if not _scope_uuid(event.environment_id) or not _scope_uuid(event.source_id):
        return _invalid(DiagnosticCode.INVALID_SCOPE, record_id=record_id)
    provenance = {
        "record_id": record_id,
        "environment_id": event.environment_id,
        "source_id": event.source_id,
    }
    if (event.schema_version, event.schema_compile_version, event.schema_sha256) != (
        SCHEMA_VERSION,
        SCHEMA_COMPILE_VERSION,
        SCHEMA_SHA256,
    ) or type(event.schema_compile_version) is not int:
        return _invalid(DiagnosticCode.INVALID_SCHEMA_REFERENCE, **provenance)
    provenance["schema_ref"] = SchemaReference(
        event.schema_version, event.schema_compile_version, event.schema_sha256
    )
    ref = event.mapping_ref
    if not _valid_reference(ref, event):
        return _invalid(DiagnosticCode.INVALID_MAPPING_REFERENCE, **provenance)
    provenance["mapping_ref"] = ref
    if not _valid_raw_references(handoff):
        return _invalid(DiagnosticCode.INVALID_PROVENANCE, **provenance)

    if not isinstance(event.payload_json, str):
        return _invalid(DiagnosticCode.INVALID_PAYLOAD, **provenance)
    try:
        payload_bytes = event.payload_json.encode("utf-8")
    except UnicodeEncodeError:
        return _invalid(DiagnosticCode.INVALID_PAYLOAD, **provenance)
    if sha256(payload_bytes).hexdigest() != event.payload_sha256:
        return _invalid(DiagnosticCode.PAYLOAD_DIGEST_MISMATCH, **provenance)
    provenance["payload_sha256"] = event.payload_sha256
    try:
        payload = read_json_object(payload_bytes)
    except ReportError:
        return _invalid(DiagnosticCode.INVALID_PAYLOAD, **provenance)
    for field, expected in (
        ("class_uid", ref.class_uid),
        ("activity_id", ref.activity_id),
        ("type_uid", ref.type_uid),
    ):
        value = payload.get(field)
        if type(value) is not int or value != expected:
            return _invalid(
                DiagnosticCode.INVALID_MAPPING_REFERENCE, f"/{field}", **provenance
            )
    if resolve_pointer(payload, "/metadata/version") != event.schema_version:
        return _invalid(
            DiagnosticCode.INVALID_SCHEMA_REFERENCE, "/metadata/version", **provenance
        )
    profile = select_profile(event.schema_version, ref)
    stamp = payload.get("time")
    if (
        "time" not in payload and event.event_time is None
        and profile is not None and profile.reference.profile_id == "ocsf.authentication.logon"
        and ref.mapping_version == "0.1.1"
    ):
        observed_at = None
    else:
        if (
            type(stamp) is not int
            or type(event.event_time) is not int
            or stamp != event.event_time
        ):
            return _invalid(DiagnosticCode.INVALID_PAYLOAD, "/time", **provenance)
        try:
            observed_at = _EPOCH + timedelta(milliseconds=stamp)
        except OverflowError:
            return _invalid(DiagnosticCode.INVALID_PAYLOAD, "/time", **provenance)
    if profile is None:
        return ExtractionResult(
            ExtractionStatus.UNSUPPORTED_PROFILE,
            diagnostics=(ExtractionDiagnostic(DiagnosticCode.UNSUPPORTED_PROFILE),),
            **provenance,
        )
    data = profile.extract(payload, str(event.environment_id), record_id, observed_at)
    status = (
        ExtractionStatus.PARTIAL
        if data.diagnostics or not data.candidates
        else ExtractionStatus.EXTRACTED
    )
    return ExtractionResult(
        status,
        profile_ref=profile.reference,
        candidates=data.candidates,
        observation=data.observation,
        source_destination_assignment=data.assignment,
        diagnostics=data.diagnostics,
        **provenance,
    )
