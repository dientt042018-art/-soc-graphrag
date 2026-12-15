"""Immutable contracts for identity resolution and its projection handoff."""

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from uuid import UUID

from soc_graphrag.cdm_core.contracts import MappingReference

from ..extraction.models import (
    ExtractionDiagnostic,
    ExtractionStatus,
    ProfileReference,
    SchemaReference,
)
from ..schema import EntityKind, ParticipantRole, ResolutionStatus

RESOLVER_VERSION = "1.0.0"


class ResolutionContractError(ValueError):
    """The normalized handoff, extraction or prepared context is inconsistent."""


class EvidenceIntegrityError(ResolutionContractError):
    """Required historical evidence is missing or differs from its pin."""


class PolicyError(ValueError):
    """The operator-pinned policy snapshot cannot be loaded or validated."""


class EvidenceMode(StrEnum):
    OCCURRENCE_BINDING = "occurrence_binding"
    VERIFIED_DOMAIN = "verified_domain"


class ResolutionReason(StrEnum):
    SCOPE_EVIDENCE_MISSING = "SCOPE_EVIDENCE_MISSING"
    ISSUER_UNVERIFIED = "ISSUER_UNVERIFIED"
    DEVICE_UID_MISSING = "DEVICE_UID_MISSING"
    PLACEHOLDER_IDENTITY = "PLACEHOLDER_IDENTITY"
    SPECIAL_ADDRESS = "SPECIAL_ADDRESS"
    TIME_EVIDENCE_MISSING = "TIME_EVIDENCE_MISSING"
    EVIDENCE_OUT_OF_INTERVAL = "EVIDENCE_OUT_OF_INTERVAL"
    APPROVAL_NOT_EFFECTIVE = "APPROVAL_NOT_EFFECTIVE"
    INSUFFICIENT_RAW_COVERAGE = "INSUFFICIENT_RAW_COVERAGE"
    CONFLICTING_CANONICAL_KEYS = "CONFLICTING_CANONICAL_KEYS"


@dataclass(frozen=True, slots=True, order=True)
class PolicyReference:
    policy_id: str
    revision: int
    sha256: str


@dataclass(frozen=True, slots=True)
class PolicySnapshotReference:
    sha256: str
    as_of: datetime


@dataclass(frozen=True, slots=True)
class BindingIdentity:
    environment_id: UUID
    source_id: UUID
    client_id: UUID
    binding_id: UUID
    external_source_id: str


@dataclass(frozen=True, slots=True)
class RawReferencePin:
    ordinal: int
    raw_record_id: UUID
    sha256: str
    locator_sha256: str


@dataclass(frozen=True, slots=True)
class RawEvidence:
    pin: RawReferencePin
    binding: BindingIdentity


@dataclass(frozen=True, slots=True)
class EvidenceLocator:
    artifact_id: str
    artifact_sha256: str
    assertion: str
    pointer: str | None
    byte_span: tuple[int, int] | None


@dataclass(frozen=True, slots=True)
class IPAddressIdentity:
    environment_id: UUID
    identity_namespace: str
    network_scope_id: str
    ip_family: int
    canonical_ip: str
    entity_id: str


@dataclass(frozen=True, slots=True)
class EndpointIdentity:
    address: IPAddressIdentity
    port: int
    protocol_num: int
    entity_id: str


@dataclass(frozen=True, slots=True)
class DeviceIdentity:
    environment_id: UUID
    identity_namespace: str
    device_uid: str
    entity_id: str


type CanonicalIdentity = IPAddressIdentity | EndpointIdentity | DeviceIdentity


@dataclass(frozen=True, slots=True)
class ResolutionEvidence:
    policy_ref: PolicyReference
    mode: EvidenceMode
    approval_ref: str
    raw_ref: RawReferencePin
    normalized_field: str
    locators: tuple[EvidenceLocator, ...]
    issuer_ref: str | None = None
    vantage_id: str | None = None
    interface_field: str | None = None


@dataclass(frozen=True, slots=True)
class KeySupport:
    identity: CanonicalIdentity
    evidence: tuple[ResolutionEvidence, ...]


@dataclass(frozen=True, slots=True)
class ResolutionDecision:
    ref_id: str
    candidate_kind: EntityKind
    role: ParticipantRole
    object_path: str
    occurrence_index: int
    status: ResolutionStatus
    support: tuple[KeySupport, ...] = ()
    diagnostics: tuple[ResolutionReason, ...] = ()
    incomplete_evidence: tuple[ResolutionEvidence, ...] = ()

    @property
    def canonical_identity(self) -> CanonicalIdentity | None:
        return (
            self.support[0].identity
            if self.status is ResolutionStatus.RESOLVED
            else None
        )

    @property
    def canonical_id(self) -> str | None:
        identity = self.canonical_identity
        return identity.entity_id if identity is not None else None

    @property
    def companion_address(self) -> IPAddressIdentity | None:
        identity = self.canonical_identity
        return identity.address if isinstance(identity, EndpointIdentity) else None

    @property
    def verified_scope(self) -> str | None:
        identity = self.canonical_identity
        if isinstance(identity, EndpointIdentity):
            return identity.address.network_scope_id
        return (
            identity.network_scope_id
            if isinstance(identity, IPAddressIdentity)
            else None
        )

    @property
    def verified_namespace(self) -> str | None:
        identity = self.canonical_identity
        if isinstance(identity, EndpointIdentity):
            return identity.address.identity_namespace
        return identity.identity_namespace if identity is not None else None

    @property
    def resolution_basis(self) -> tuple[EvidenceMode, ...]:
        return tuple(sorted({item.mode for item in self.evidence}))

    @property
    def evidence(self) -> tuple[ResolutionEvidence, ...]:
        return (
            tuple(item for group in self.support for item in group.evidence)
            + self.incomplete_evidence
        )

    @property
    def policy_references(self) -> tuple[PolicyReference, ...]:
        return tuple(sorted({item.policy_ref for item in self.evidence}))


@dataclass(frozen=True, slots=True)
class ResolutionResult:
    record_id: str
    environment_id: UUID
    source_id: UUID
    payload_sha256: str
    mapping_ref: MappingReference
    schema_ref: SchemaReference
    profile_ref: ProfileReference | None
    raw_references: tuple[RawReferencePin, ...]
    resolver_version: str
    policy_snapshot_ref: PolicySnapshotReference
    extraction_status: ExtractionStatus
    upstream_diagnostics: tuple[ExtractionDiagnostic, ...]
    decisions: tuple[ResolutionDecision, ...]
