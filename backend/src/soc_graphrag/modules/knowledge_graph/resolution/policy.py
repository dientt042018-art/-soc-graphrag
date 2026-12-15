"""Load a bounded, operator-pinned snapshot of identity scope assertions."""

import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256
from ipaddress import ip_address, ip_network
from typing import Annotated, Literal

from pydantic import (
    UUID4,
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StringConstraints,
    ValidationError,
    model_validator,
)

from soc_graphrag.cdm_core.contracts import MappingReference
from soc_graphrag.cdm_core.mapping_engine.toolkit_reports import (
    ReportError,
    read_json_object,
)

from ...normalization.source_adapter.json_pointer import (
    InvalidJsonPointer,
    PointerResult,
    resolve_pointer,
)
from ...source_registry.provisioning import ProvisioningConfig
from ..extraction.models import ProfileReference
from ..extraction.profiles import select_profile
from ..schema import EntityKind, ParticipantRole
from .models import (
    BindingIdentity,
    EvidenceLocator,
    EvidenceMode,
    PolicyError,
    PolicyReference,
    PolicySnapshotReference,
)

_MAX_DOC = 262_144
_MAX_ARTIFACT = 8 * 1024**2
_UTC_MS = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d{1,3})?(Z|\+00:00)")
_PLACEHOLDERS = frozenset(
    {"", "unknown", "unspecified", "n/a", "na", "none", "null", "undefined", "-"}
)


def is_placeholder(value: str) -> bool:
    digits = value.replace("-", "")
    return value.casefold() in _PLACEHOLDERS or bool(digits and set(digits) == {"0"})


def _component(value: str) -> str:
    if value.strip() != value or not value.isprintable() or is_placeholder(value):
        raise ValueError("Expected a non-placeholder identity component")
    return value


def _instant(value: object) -> datetime:
    if not isinstance(value, str) or not _UTC_MS.fullmatch(value):
        raise ValueError("Expected a UTC timestamp at millisecond precision")
    return datetime.fromisoformat(value)


def _version(value: object) -> int:
    if type(value) is not int or value != 1:
        raise ValueError("Expected schema version 1")
    return value


Component = Annotated[
    str, StringConstraints(max_length=256), AfterValidator(_component)
]
Digest = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
Instant = Annotated[datetime, BeforeValidator(_instant)]
Version = Annotated[int, BeforeValidator(_version)]
Revision = Annotated[int, Field(gt=0, le=2**31 - 1)]
Assertion = Literal["occurrence", "topology", "link", "issuer"]


class _Document(BaseModel):
    model_config = ConfigDict(
        extra="forbid", strict=True, frozen=True, hide_input_in_errors=True
    )


class _PolicyPin(_Document):
    policy_id: Component
    revision: Revision
    sha256: Digest


class _ArtifactPin(_Document):
    artifact_id: Component
    sha256: Digest


class _Manifest(_Document):
    schema_version: Version
    as_of: Instant
    policies: tuple[_PolicyPin, ...] = Field(max_length=256)
    registry_sha256: tuple[Digest, ...] = Field(max_length=32)
    artifacts: tuple[_ArtifactPin, ...] = Field(max_length=256)


class _ProfilePin(_Document):
    profile_id: Component
    version: Component


class _Locator(_Document):
    artifact_id: Component
    assertion: Assertion
    pointer: str | None = Field(default=None, max_length=512)
    byte_span: tuple[int, int] | None = None

    @model_validator(mode="after")
    def check_locator(self):
        if (self.pointer is None) == (self.byte_span is None):
            raise ValueError("Expected one JSON Pointer or byte span")
        return self


class OccurrenceConditions(_Document):
    raw_record_id: UUID4
    raw_sha256: Digest
    payload_sha256: Digest
    normalized_field: Component
    value: Component


class DomainConditions(_Document):
    vantage_id: Component
    interface_uid: Component | None = None
    exact_ip: Component | None = None
    cidr: Component | None = None
    broadcast_subnet: Component | None = None

    @model_validator(mode="after")
    def check_networks(self):
        if self.exact_ip is not None and (
            "%" in self.exact_ip
            or ip_address(self.exact_ip).compressed != self.exact_ip
        ):
            raise ValueError("Expected a canonical IP literal")
        for value in (self.cidr, self.broadcast_subnet):
            if value is not None and str(ip_network(value)) != value:
                raise ValueError("Expected a canonical CIDR")
        if self.exact_ip is not None and self.cidr is not None:
            if ip_address(self.exact_ip) not in ip_network(self.cidr):
                raise ValueError("IP selector falls outside CIDR")
        if self.broadcast_subnet is not None:
            subnet = ip_network(self.broadcast_subnet)
            if subnet.version != 4 or subnet.prefixlen > 30:
                raise ValueError("Expected an IPv4 subnet with a broadcast address")
        return self


_OCCURRENCES = {
    (4001, ParticipantRole.SOURCE_ENDPOINT): (
        "/src_endpoint",
        {EntityKind.ENDPOINT, EntityKind.IP_ADDRESS},
    ),
    (4001, ParticipantRole.DESTINATION_ENDPOINT): (
        "/dst_endpoint",
        {EntityKind.ENDPOINT, EntityKind.IP_ADDRESS},
    ),
    (3002, ParticipantRole.SOURCE_ENDPOINT): ("/src_endpoint", {EntityKind.IP_ADDRESS}),
    (5001, ParticipantRole.INVENTORY_SUBJECT): ("/device", {EntityKind.DEVICE}),
    (5001, ParticipantRole.INVENTORY_ADDRESS): ("/device/ip", {EntityKind.IP_ADDRESS}),
}


class IdentityScopePolicy(_Document):
    schema_version: Version
    policy_id: Component
    revision: Revision
    environment_id: UUID4
    source_id: UUID4
    client_id: UUID4
    binding_id: UUID4
    external_source_id: Component
    profile_ref: _ProfilePin
    mapping_ref: MappingReference
    role: ParticipantRole
    object_path: Component
    candidate_kind: EntityKind
    identity_namespace: Component
    network_scope_id: Component | None = None
    issuer_ref: Component | None = None
    evidence_mode: EvidenceMode
    conditions: OccurrenceConditions | DomainConditions
    valid_from: Instant
    valid_until: Instant
    approved_at: Instant
    approval_ref: Component
    evidence_refs: tuple[_Locator, ...] = Field(min_length=1, max_length=32)

    @property
    def binding(self) -> BindingIdentity:
        return _binding(self)

    @model_validator(mode="after")
    def check_policy(self):
        ref = self.mapping_ref
        profile = select_profile(ref.schema_version, ref)
        if (
            profile is None
            or ref.config_format_version != 1
            or ref.type_uid != ref.class_uid * 100 + ref.activity_id
            or self.profile_ref.model_dump()
            != {
                "profile_id": profile.reference.profile_id,
                "version": profile.reference.version,
            }
        ):
            raise ValueError("Incompatible profile or mapping pin")
        path, kinds = _OCCURRENCES.get((ref.class_uid, self.role), (None, ()))
        if self.object_path != path or self.candidate_kind not in kinds:
            raise ValueError("Incompatible participant role, path or kind")
        if self.valid_from >= self.valid_until:
            raise ValueError("Expected a nonempty validity interval")
        assertions = {item.assertion for item in self.evidence_refs}
        occurrence = self.evidence_mode is EvidenceMode.OCCURRENCE_BINDING
        if occurrence != isinstance(self.conditions, OccurrenceConditions):
            raise ValueError("Incompatible evidence conditions")
        if occurrence and "occurrence" not in assertions:
            raise ValueError("Occurrence binding requires occurrence evidence")
        device = self.candidate_kind is EntityKind.DEVICE
        if device:
            if (
                self.network_scope_id is not None
                or self.issuer_ref is None
                or "issuer" not in assertions
            ):
                raise ValueError("Device policy requires issuer evidence")
        elif (
            self.issuer_ref is not None
            or self.network_scope_id is None
            or self.network_scope_id.casefold()
            in {"internal", "external", "other", "0", "1", "2", "99"}
            or not assertions.intersection({"topology", "link"})
        ):
            raise ValueError("Address policy requires verified network scope evidence")
        self._check_conditions(device, assertions)
        return self

    def _check_conditions(self, device: bool, assertions: set[str]) -> None:
        conditions = self.conditions
        if isinstance(conditions, OccurrenceConditions):
            field = "/device/uid" if device else self.object_path
            if not device and self.role is not ParticipantRole.INVENTORY_ADDRESS:
                field += "/ip"
            if field != conditions.normalized_field:
                raise ValueError(
                    "Occurrence binding points at the wrong identity field"
                )
            if not device and (
                "%" in conditions.value
                or ip_address(conditions.value).compressed != conditions.value
            ):
                raise ValueError("Occurrence binding requires a canonical address")
        elif device and any(
            (conditions.exact_ip, conditions.cidr, conditions.broadcast_subnet)
        ):
            raise ValueError("IP selectors cannot certify a device UID")
        elif "link" in assertions and conditions.interface_uid is None:
            raise ValueError("A domain link assertion requires an interface selector")


@dataclass(frozen=True, slots=True)
class PolicyEntry:
    reference: PolicyReference
    policy: IdentityScopePolicy
    profile_ref: ProfileReference
    evidence: tuple[EvidenceLocator, ...]


@dataclass(frozen=True, slots=True)
class VerifiedPolicySnapshot:
    reference: PolicySnapshotReference
    entries: tuple[PolicyEntry, ...]


def _binding(source) -> BindingIdentity:
    return BindingIdentity(
        source.environment_id,
        source.source_id,
        source.client_id,
        source.binding_id,
        source.external_source_id,
    )


def _verified_bytes(data: bytes | None, digest: str, limit: int) -> bytes:
    if (
        not isinstance(data, bytes)
        or not 0 < len(data) <= limit
        or sha256(data).hexdigest() != digest
    ):
        raise PolicyError(
            "Missing content, size limit or SHA-256 mismatch in policy snapshot"
        )
    return data


def _verified_locator(
    locator: _Locator, artifacts: Mapping[str, tuple[str, bytes]]
) -> EvidenceLocator:
    artifact = artifacts.get(locator.artifact_id)
    if artifact is None:
        raise PolicyError("Policy references an unpinned evidence artifact")
    digest, data = artifact
    if locator.pointer is not None:
        value = resolve_pointer(read_json_object(data), locator.pointer)
        if value is PointerResult.MISSING or value is None:
            raise PolicyError("Policy evidence pointer does not identify a value")
    elif not (0 <= locator.byte_span[0] < locator.byte_span[1] <= len(data)):
        raise PolicyError("Policy evidence byte span is outside the pinned artifact")
    return EvidenceLocator(
        locator.artifact_id,
        digest,
        locator.assertion,
        locator.pointer,
        locator.byte_span,
    )


def load_policy_snapshot(
    manifest_bytes: bytes,
    *,
    approved_sha256: str,
    policy_documents: Mapping[str, bytes],
    registry_documents: Mapping[str, bytes],
    evidence_artifacts: Mapping[str, bytes],
) -> VerifiedPolicySnapshot:
    """Validate bytes against a manifest pin supplied by the trusted caller."""
    try:
        manifest_wire = _verified_bytes(manifest_bytes, approved_sha256, _MAX_DOC)
        read_json_object(manifest_wire)
        manifest = _Manifest.model_validate_json(manifest_wire)
        if (
            len({(pin.policy_id, pin.revision) for pin in manifest.policies})
            != len(manifest.policies)
            or len({pin.artifact_id for pin in manifest.artifacts})
            != len(manifest.artifacts)
            or len(set(manifest.registry_sha256)) != len(manifest.registry_sha256)
        ):
            raise PolicyError("Duplicate policy revision, artifact ID or registry pin")

        bindings: dict[UUID4, BindingIdentity] = {}
        for digest in manifest.registry_sha256:
            wire = _verified_bytes(registry_documents.get(digest), digest, _MAX_DOC)
            registry = ProvisioningConfig.model_validate(read_json_object(wire))
            for item in registry.bindings:
                binding = _binding(item)
                if bindings.setdefault(binding.binding_id, binding) != binding:
                    raise PolicyError("Pinned source registries disagree on a binding")

        artifacts = {
            pin.artifact_id: (
                pin.sha256,
                _verified_bytes(
                    evidence_artifacts.get(pin.artifact_id), pin.sha256, _MAX_ARTIFACT
                ),
            )
            for pin in manifest.artifacts
        }
        entries = []
        for pin in manifest.policies:
            wire = _verified_bytes(
                policy_documents.get(pin.sha256), pin.sha256, _MAX_DOC
            )
            read_json_object(wire)
            policy = IdentityScopePolicy.model_validate_json(wire)
            if (policy.policy_id, policy.revision) != (pin.policy_id, pin.revision):
                raise PolicyError("Policy ID or revision differs from manifest")
            if policy.binding != bindings.get(policy.binding_id):
                raise PolicyError("Policy binding differs from pinned Source Registry")
            locators = tuple(
                _verified_locator(locator, artifacts)
                for locator in policy.evidence_refs
            )
            if len(set(locators)) != len(locators):
                raise PolicyError("Duplicate policy evidence locator")
            entries.append(
                PolicyEntry(
                    PolicyReference(pin.policy_id, pin.revision, pin.sha256),
                    policy,
                    ProfileReference(**policy.profile_ref.model_dump()),
                    tuple(
                        sorted(
                            locators,
                            key=lambda ref: (
                                ref.artifact_id,
                                ref.assertion,
                                ref.pointer or "",
                                ref.byte_span or (),
                            ),
                        )
                    ),
                )
            )
        return VerifiedPolicySnapshot(
            PolicySnapshotReference(approved_sha256, manifest.as_of),
            tuple(sorted(entries, key=lambda entry: entry.reference)),
        )
    except (ReportError, ValidationError, InvalidJsonPointer) as exc:
        error = (
            exc.errors(include_input=False)[0]
            if isinstance(exc, ValidationError)
            else None
        )
        location = ".".join(map(str, error["loc"])) if error else "JSON or locator"
        raise PolicyError(
            f"Invalid policy snapshot field: {location or 'contract'}"
        ) from None
