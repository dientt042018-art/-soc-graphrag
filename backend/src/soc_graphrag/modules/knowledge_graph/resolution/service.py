"""Resolve only canonical keys supported by pinned, applicable identity evidence."""

from collections.abc import Callable
from dataclasses import dataclass, fields, is_dataclass
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from ipaddress import IPv4Address, ip_address, ip_network
from uuid import UUID

from soc_graphrag.cdm_core.contracts import MappingReference
from soc_graphrag.cdm_core.mapping_engine.toolkit_reports import (
    ReportError,
    read_json_object,
)

from ...normalized_storage.models import GraphHandoffItem
from ...raw_ingestion.errors import RawIntegrityError
from ...raw_ingestion.models import RawRecord
from ..extraction import (
    EntityCandidate,
    ExtractionResult,
    ExtractionStatus,
    extract_entities,
)
from ..extraction.models import DiagnosticCode, HintKind
from ..schema import (
    EntityKind,
    ParticipantRole,
    ResolutionStatus,
    device_id,
    endpoint_id,
    ip_address_id,
)
from .models import (
    RESOLVER_VERSION,
    BindingIdentity,
    DeviceIdentity,
    EndpointIdentity,
    EvidenceIntegrityError,
    IPAddressIdentity,
    KeySupport,
    RawEvidence,
    RawReferencePin,
    ResolutionContractError,
    ResolutionDecision,
    ResolutionEvidence,
    ResolutionReason,
    ResolutionResult,
)
from .policy import (
    OccurrenceConditions,
    PolicyEntry,
    VerifiedPolicySnapshot,
    is_placeholder,
)

_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


@dataclass(frozen=True, slots=True)
class VerifiedPolicyContext:
    snapshot: VerifiedPolicySnapshot
    record_id: str
    payload_sha256: str
    raw_evidence: tuple[RawEvidence, ...]


def _pins(handoff: GraphHandoffItem) -> tuple[RawReferencePin, ...]:
    pins = []
    if not isinstance(handoff, GraphHandoffItem) or not handoff.raw_references:
        raise EvidenceIntegrityError("Missing ordered raw lineage")
    for ordinal, reference in enumerate(handoff.raw_references):
        try:
            wire = reference.reference_json.encode("utf-8")
            metadata = read_json_object(wire)
            digest = metadata.get("sha256")
        except (AttributeError, UnicodeEncodeError, ReportError):
            raise EvidenceIntegrityError("Malformed raw lineage locator") from None
        if (
            type(reference.ordinal) is not int
            or reference.ordinal != ordinal
            or metadata.get("kind") != "cdm.raw.record.v1"
            or metadata.get("raw_record_id") != str(reference.raw_record_id)
            or metadata.get("environment_id") != str(handoff.event.environment_id)
            or metadata.get("source_id") != str(handoff.event.source_id)
            or not isinstance(digest, str)
            or len(digest) != 64
            or any(c not in "0123456789abcdef" for c in digest)
        ):
            raise EvidenceIntegrityError("Raw lineage pin, scope or ordinal differs")
        pins.append(
            RawReferencePin(
                ordinal, reference.raw_record_id, digest, sha256(wire).hexdigest()
            )
        )
    return tuple(pins)


def prepare_policy_context(
    handoff: GraphHandoffItem,
    snapshot: VerifiedPolicySnapshot,
    read_raw: Callable[[UUID], RawRecord | None],
) -> VerifiedPolicyContext:
    """Read exact archived sources through a caller-owned RawRepository.read()."""
    evidence = []
    for pin in _pins(handoff):
        try:
            raw = read_raw(pin.raw_record_id)
        except RawIntegrityError:
            raise EvidenceIntegrityError("Invalid stored raw evidence") from None
        if raw is None:
            raise EvidenceIntegrityError("Referenced raw evidence does not exist")
        source = raw.source
        if (
            raw.raw_record_id != pin.raw_record_id
            or raw.payload_sha256 != pin.sha256
            or len(raw.raw_payload) != raw.payload_size_bytes
            or sha256(raw.raw_payload).hexdigest() != pin.sha256
            or (source.environment_id, source.source_id)
            != (handoff.event.environment_id, handoff.event.source_id)
        ):
            raise EvidenceIntegrityError(
                "Raw bytes, identifier or immutable source scope differs"
            )
        evidence.append(
            RawEvidence(
                pin,
                BindingIdentity(
                    source.environment_id,
                    source.source_id,
                    source.client_id,
                    source.binding_id,
                    source.external_source_id,
                ),
            )
        )
    return VerifiedPolicyContext(
        snapshot,
        str(handoff.event.event_id),
        handoff.event.payload_sha256,
        tuple(evidence),
    )


def _same_values(value, expected) -> bool:
    # Equality alone treats JSON booleans as integers and StrEnum as plain strings.
    if type(value) is not type(expected):
        return False
    if isinstance(expected, tuple):
        return len(value) == len(expected) and all(
            _same_values(a, b) for a, b in zip(value, expected, strict=True)
        )
    if is_dataclass(expected):
        return all(
            _same_values(getattr(value, field.name), getattr(expected, field.name))
            for field in fields(expected)
        )
    if isinstance(expected, MappingReference):
        return all(
            _same_values(getattr(value, name), getattr(expected, name))
            for name in MappingReference.model_fields
        )
    return value == expected


def _event_instants(payload: dict, is_flow: bool) -> tuple[datetime, ...]:
    if "time" not in payload:
        # Extraction already checked the approved missing-time profile.
        return ()
    stamps = (payload["time"],)
    interval = (
        {
            field: payload[field]
            for field in ("start_time", "end_time")
            if field in payload
        }
        if is_flow
        else {}
    )
    if any(type(value) is not int for value in interval.values()):
        raise ResolutionContractError(
            "Flow time interval requires integer milliseconds"
        )
    try:
        if len(interval) == 1:
            # Reject a malformed instant even when its counterpart is missing.
            _EPOCH + timedelta(milliseconds=next(iter(interval.values())))
            return ()
        if interval:
            start, end = interval["start_time"], interval["end_time"]
            if start > end:
                raise ResolutionContractError("Flow time interval is reversed")
            stamps += (start, end)
        return tuple(_EPOCH + timedelta(milliseconds=value) for value in stamps)
    except OverflowError:
        raise ResolutionContractError(
            "Flow time interval is outside the supported UTC range"
        ) from None


def _decision(candidate, status, support=(), diagnostics=(), incomplete_evidence=()):
    return ResolutionDecision(
        candidate.ref_id,
        candidate.candidate_kind,
        candidate.role,
        candidate.object_path,
        candidate.occurrence_index,
        status,
        support,
        diagnostics,
        incomplete_evidence,
    )


def _canonical_identity(candidate, policy, hints, address):
    env = policy.environment_id
    namespace = policy.identity_namespace
    if candidate.candidate_kind is EntityKind.DEVICE:
        uid = hints[HintKind.UID].value
        return DeviceIdentity(env, namespace, uid, device_id(str(env), namespace, uid))
    scope = policy.network_scope_id
    ip = address.compressed
    companion = IPAddressIdentity(
        env,
        namespace,
        scope,
        address.version,
        ip,
        ip_address_id(str(env), namespace, scope, ip),
    )
    if candidate.candidate_kind is EntityKind.IP_ADDRESS:
        return companion
    port, protocol = hints[HintKind.PORT].value, hints[HintKind.PROTOCOL_NUM].value
    return EndpointIdentity(
        companion,
        port,
        protocol,
        endpoint_id(str(env), namespace, scope, ip, port, protocol),
    )


def _candidate_entries(candidate, extracted, entries):
    for entry in entries:
        policy = entry.policy
        if (
            policy.mapping_ref == extracted.mapping_ref
            and entry.profile_ref == extracted.profile_ref
            and policy.role is candidate.role
            and policy.object_path == candidate.object_path
            and policy.candidate_kind is candidate.candidate_kind
        ):
            yield entry


def _applies(entry, raw, extracted, hint, address, interface):
    policy = entry.policy
    if policy.binding != raw.binding:
        return False
    conditions = policy.conditions
    if isinstance(conditions, OccurrenceConditions):
        return (
            (conditions.raw_record_id, conditions.raw_sha256)
            == (raw.pin.raw_record_id, raw.pin.sha256)
            and conditions.payload_sha256 == extracted.payload_sha256
            and (conditions.normalized_field, conditions.value)
            == (hint.path, hint.value)
        )
    return (
        (conditions.interface_uid is None or conditions.interface_uid == interface)
        and (conditions.exact_ip is None or conditions.exact_ip == hint.value)
        and (conditions.cidr is None or address in ip_network(conditions.cidr))
    )


def _evidence(
    entry: PolicyEntry, raw: RawEvidence, field: str, interface_field: str | None
) -> ResolutionEvidence:
    policy = entry.policy
    return ResolutionEvidence(
        entry.reference,
        policy.evidence_mode,
        policy.approval_ref,
        raw.pin,
        field,
        entry.evidence,
        policy.issuer_ref,
        getattr(policy.conditions, "vantage_id", None),
        interface_field
        if getattr(policy.conditions, "interface_uid", None) is not None
        else None,
    )


def _resolve(candidate: EntityCandidate, extracted, context, instants, payload):
    if candidate.candidate_kind is EntityKind.ACCOUNT:
        # No issuer-scoped account identity policy exists in P0.
        return _decision(
            candidate, ResolutionStatus.UNRESOLVED,
            diagnostics=(ResolutionReason.ISSUER_UNVERIFIED,),
        )
    hints = {hint.kind: hint for hint in candidate.identity_hints}
    device = candidate.candidate_kind is EntityKind.DEVICE
    identity_hint = hints.get(HintKind.UID if device else HintKind.IP)
    if identity_hint is None:
        return _decision(
            candidate,
            ResolutionStatus.UNRESOLVED,
            diagnostics=(ResolutionReason.DEVICE_UID_MISSING,),
        )
    value = identity_hint.value
    if device and (is_placeholder(value) or not value.isprintable()):
        return _decision(
            candidate,
            ResolutionStatus.UNRESOLVED,
            diagnostics=(ResolutionReason.PLACEHOLDER_IDENTITY,),
        )
    address = None if device else ip_address(value)
    operational_address = getattr(address, "ipv4_mapped", None) or address
    if operational_address is not None and (
        operational_address.is_unspecified
        or operational_address.is_multicast
        or operational_address.is_loopback
        or operational_address == IPv4Address("255.255.255.255")
    ):
        return _decision(
            candidate,
            ResolutionStatus.UNRESOLVED,
            diagnostics=(ResolutionReason.SPECIAL_ADDRESS,),
        )
    if not instants:
        return _decision(
            candidate,
            ResolutionStatus.UNRESOLVED,
            diagnostics=(ResolutionReason.TIME_EVIDENCE_MISSING,),
        )

    interface_hint = hints.get(HintKind.INTERFACE_UID)
    interface = interface_hint.value if interface_hint else None
    interface_field = interface_hint.path if interface_hint else None
    if candidate.role is ParticipantRole.INVENTORY_ADDRESS:
        interface = payload["device"].get("interface_uid")
        interface_field = "/device/interface_uid"
    support = {}
    reasons = set()
    for entry in _candidate_entries(candidate, extracted, context.snapshot.entries):
        policy = entry.policy
        for raw in context.raw_evidence:
            if not _applies(entry, raw, extracted, identity_hint, address, interface):
                continue
            if policy.approved_at > context.snapshot.reference.as_of:
                reasons.add(ResolutionReason.APPROVAL_NOT_EFFECTIVE)
                continue
            if not all(
                policy.valid_from <= instant < policy.valid_until
                for instant in instants
            ):
                reasons.add(ResolutionReason.EVIDENCE_OUT_OF_INTERVAL)
                continue
            subnet = getattr(policy.conditions, "broadcast_subnet", None)
            if (
                subnet is not None
                and operational_address == ip_network(subnet).broadcast_address
            ):
                return _decision(
                    candidate,
                    ResolutionStatus.UNRESOLVED,
                    diagnostics=(ResolutionReason.SPECIAL_ADDRESS,),
                )
            if (
                operational_address is not None
                and operational_address.is_link_local
                and not any(loc.assertion == "link" for loc in entry.evidence)
            ):
                reasons.add(ResolutionReason.SCOPE_EVIDENCE_MISSING)
                continue
            identity = _canonical_identity(candidate, policy, hints, address)
            support.setdefault(identity, []).append(
                _evidence(entry, raw, identity_hint.path, interface_field)
            )

    groups = tuple(
        KeySupport(identity, tuple(evidence))
        for identity, evidence in sorted(
            support.items(), key=lambda entry: entry[0].entity_id
        )
    )
    if len(groups) > 1:
        return _decision(
            candidate,
            ResolutionStatus.AMBIGUOUS,
            groups,
            (ResolutionReason.CONFLICTING_CANONICAL_KEYS,),
        )
    if groups:
        covered = {e.raw_ref.ordinal for e in groups[0].evidence}
        if len(covered) == len(context.raw_evidence):
            return _decision(candidate, ResolutionStatus.RESOLVED, groups)
        reasons.add(ResolutionReason.INSUFFICIENT_RAW_COVERAGE)
    if not reasons:
        reasons.add(
            ResolutionReason.ISSUER_UNVERIFIED
            if device
            else ResolutionReason.SCOPE_EVIDENCE_MISSING
        )
    return _decision(
        candidate,
        ResolutionStatus.UNRESOLVED,
        diagnostics=tuple(sorted(reasons)),
        incomplete_evidence=groups[0].evidence if groups else (),
    )


def resolve_entities(
    handoff: GraphHandoffItem,
    extracted: ExtractionResult,
    context: VerifiedPolicyContext,
) -> ResolutionResult:
    """Pure resolution over one verified normalized event and immutable evidence."""
    actual = extract_entities(handoff)
    if actual.status is not ExtractionStatus.INVALID_INPUT and not _same_values(
        extracted, actual
    ):
        raise ResolutionContractError(
            "Extraction does not match the normalized handoff"
        )
    return _resolve_verified_extraction(handoff, actual, context)


def _resolve_verified_extraction(
    handoff: GraphHandoffItem,
    actual: ExtractionResult,
    context: VerifiedPolicyContext,
) -> ResolutionResult:
    """Internal path for the exact extraction produced in the same pipeline call."""
    if actual.status is ExtractionStatus.INVALID_INPUT:
        if any(
            issue.code is DiagnosticCode.INVALID_PROVENANCE
            for issue in actual.diagnostics
        ):
            raise EvidenceIntegrityError("Invalid extraction lineage")
        raise ResolutionContractError("Invalid normalized handoff")
    pins = _pins(handoff)
    if (
        (context.record_id, context.payload_sha256)
        != (actual.record_id, actual.payload_sha256)
        or tuple(evidence.pin for evidence in context.raw_evidence) != pins
        or any(
            (evidence.binding.environment_id, evidence.binding.source_id)
            != (actual.environment_id, actual.source_id)
            for evidence in context.raw_evidence
        )
    ):
        raise EvidenceIntegrityError(
            "Prepared evidence differs from handoff provenance"
        )

    decisions = ()
    if actual.profile_ref is not None:
        payload = read_json_object(handoff.event.payload_json.encode("utf-8"))
        instants = _event_instants(payload, actual.mapping_ref.class_uid == 4001)
        decisions = tuple(
            _resolve(item, actual, context, instants, payload)
            for item in actual.candidates
        )
    return ResolutionResult(
        actual.record_id,
        actual.environment_id,
        actual.source_id,
        actual.payload_sha256,
        actual.mapping_ref,
        actual.schema_ref,
        actual.profile_ref,
        pins,
        RESOLVER_VERSION,
        context.snapshot.reference,
        actual.status,
        actual.diagnostics,
        decisions,
    )
