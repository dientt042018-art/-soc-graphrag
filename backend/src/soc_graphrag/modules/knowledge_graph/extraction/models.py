"""Immutable extraction contracts between normalized handoff and resolution."""

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from uuid import UUID

from soc_graphrag.cdm_core.contracts import MappingReference

from ..schema import EntityKind, OriginKind, ParticipantRole


class ExtractionStatus(StrEnum):
    EXTRACTED = "EXTRACTED"
    PARTIAL = "PARTIAL"
    UNSUPPORTED_PROFILE = "UNSUPPORTED_PROFILE"
    INVALID_INPUT = "INVALID_INPUT"


class DiagnosticCode(StrEnum):
    GRAPH_INELIGIBLE = "GRAPH_INELIGIBLE"
    INVALID_RECORD_IDENTITY = "INVALID_RECORD_IDENTITY"
    INVALID_SCOPE = "INVALID_SCOPE"
    INVALID_SCHEMA_REFERENCE = "INVALID_SCHEMA_REFERENCE"
    INVALID_MAPPING_REFERENCE = "INVALID_MAPPING_REFERENCE"
    INVALID_PAYLOAD = "INVALID_PAYLOAD"
    PAYLOAD_DIGEST_MISMATCH = "PAYLOAD_DIGEST_MISMATCH"
    INVALID_PROVENANCE = "INVALID_PROVENANCE"
    UNSUPPORTED_PROFILE = "UNSUPPORTED_PROFILE"
    MISSING_PARTICIPANT = "MISSING_PARTICIPANT"
    INVALID_PARTICIPANT = "INVALID_PARTICIPANT"
    MISSING_FIELD = "MISSING_FIELD"
    INVALID_FIELD = "INVALID_FIELD"
    NO_IDENTITY_HINTS = "NO_IDENTITY_HINTS"
    NO_OBSERVATION_DATA = "NO_OBSERVATION_DATA"


class HintKind(StrEnum):
    UID = "uid"
    HOSTNAME = "hostname"
    USERNAME = "username"
    IP = "ip"
    MAC = "mac"
    DOMAIN = "domain"
    INTERFACE_UID = "interface_uid"
    OCSF_NETWORK_SCOPE_ID = "ocsf_network_scope_id"
    OCSF_NETWORK_SCOPE = "ocsf_network_scope"
    PORT = "port"
    PROTOCOL_NUM = "protocol_num"


@dataclass(frozen=True, slots=True)
class ExtractionDiagnostic:
    code: DiagnosticCode
    path: str | None = None


@dataclass(frozen=True, slots=True)
class IdentityHint:
    kind: HintKind
    value: str | int
    path: str
    endpoint_tuple_component: bool = False
    origin_kind: OriginKind = OriginKind.NORMALIZED


@dataclass(frozen=True, slots=True)
class EntityCandidate:
    ref_id: str
    candidate_kind: EntityKind
    role: ParticipantRole
    object_path: str
    occurrence_index: int
    identity_hints: tuple[IdentityHint, ...]


@dataclass(frozen=True, slots=True)
class InventoryObservationData:
    observation_id: str
    subject_ref_id: str
    object_path: str
    occurrence_index: int
    observed_at: datetime
    attribute_locators: tuple[str, ...]
    observed_hostname: str | None = None
    observed_ip: str | None = None
    observed_mac: str | None = None
    os_name: str | None = None
    os_version: str | None = None
    os_type_id: int | None = None
    origin_kind: OriginKind = OriginKind.SOURCE_REPORTED
    time_path: str = "/time"


@dataclass(frozen=True, slots=True)
class SourceDestinationAssignment:
    known: bool
    path: str = "/is_src_dst_assignment_known"


@dataclass(frozen=True, slots=True)
class SchemaReference:
    version: str
    compile_version: int
    sha256: str


@dataclass(frozen=True, slots=True)
class ProfileReference:
    profile_id: str
    version: str


@dataclass(frozen=True, slots=True)
class ExtractionResult:
    status: ExtractionStatus
    record_id: str | None = None
    environment_id: UUID | None = None
    source_id: UUID | None = None
    payload_sha256: str | None = None
    mapping_ref: MappingReference | None = None
    schema_ref: SchemaReference | None = None
    profile_ref: ProfileReference | None = None
    candidates: tuple[EntityCandidate, ...] = ()
    observation: InventoryObservationData | None = None
    source_destination_assignment: SourceDestinationAssignment | None = None
    diagnostics: tuple[ExtractionDiagnostic, ...] = ()
