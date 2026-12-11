from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import (
    UUID4,
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    model_validator,
)

from soc_graphrag.cdm_core.contracts import (
    InputEvidenceIssue,
    MappingInput,
    SourceEvidence,
)

from ..parsers.models import ParserConfigReference, ParserReference, ParsingEvidence
from ..source_adapter.models import ProfileDigest, ProfileId, ProfileReference

Identifier = Annotated[
    str, StringConstraints(strict=True, max_length=256, pattern=r"\S")
]
EvidenceRef = Annotated[
    str,
    StringConstraints(
        strict=True, max_length=256, pattern=r"^[a-z][a-z0-9._-]*:[A-Za-z0-9._:/-]+$"
    ),
]
EvidenceRefs = Annotated[tuple[EvidenceRef, ...], Field(min_length=1, max_length=16)]


class _TrustedInput(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)


class EvidenceScope(_TrustedInput):
    environment_id: UUID4
    source_id: UUID4
    raw_record_id: UUID4
    payload_sha256: ProfileDigest
    binding_id: UUID4 | None = None
    valid_from: AwareDatetime
    valid_until: AwareDatetime

    @model_validator(mode="after")
    def validate_window(self) -> Self:
        if self.valid_from >= self.valid_until:
            raise ValueError("Evidence validity window must have positive duration")
        return self


class ProducerAttestation(_TrustedInput):
    scope: EvidenceScope
    origin: Literal["approved_configuration", "trusted_internal_caller"]
    producer_type: ProfileId
    original_event_type: ProfileId
    parser_config_reference: ParserConfigReference
    semantic_rule: ProfileId
    references: EvidenceRefs = Field(repr=False)


class TemporalAttestation(_TrustedInput):
    scope: EvidenceScope
    origin: Literal["adapter", "parser", "manifest", "collection_system"]
    references: EvidenceRefs = Field(repr=False)
    year: Annotated[int, Field(strict=True, ge=1, le=9999)] | None = None
    utc_offset: Identifier | None = None
    iana_zone: Identifier | None = None
    fold: Annotated[int, Field(strict=True, ge=0, le=1)] | None = None
    snapshot_time_iso8601: Identifier | None = None
    fold_references: Annotated[tuple[EvidenceRef, ...], Field(max_length=16)] = Field(
        default=(), repr=False
    )


class BuildContext(_TrustedInput):
    """Supplied only by a trusted internal caller after authorizing the evidence."""

    processing_run_id: Identifier
    processing_unit_id: Identifier
    producer: ProducerAttestation | None = Field(default=None, repr=False)
    time: TemporalAttestation | None = Field(default=None, repr=False)


class BuildStatus(StrEnum):
    BUILT = "BUILT"
    UPSTREAM_FAILED = "UPSTREAM_FAILED"
    INVALID_INPUT = "INVALID_INPUT"
    CONFIGURATION_ERROR = "CONFIGURATION_ERROR"
    EVIDENCE_CONFLICT = "EVIDENCE_CONFLICT"


@dataclass(frozen=True, slots=True)
class AliasTrace:
    source_pointer: str
    destination_pointer: str
    alias_reference: ParserConfigReference
    raw_reference: dict[str, str] = field(repr=False)
    action: Literal["copied", "matched"] = "copied"


@dataclass(frozen=True, slots=True)
class PreparationTrace:
    source_type_policy: str
    source_type_policy_version: str
    profile_reference: ProfileReference
    parser_reference: ParserReference
    parser_config_reference: ParserConfigReference
    parsing_evidence: ParsingEvidence = field(repr=False)
    raw_reference: dict[str, str] = field(repr=False)
    source_binding_id: UUID = field(repr=False)
    source_received_at: datetime = field(repr=False)
    input_sha256: str = field(repr=False)
    producer_attestation: ProducerAttestation | None = field(default=None, repr=False)
    aliases: tuple[AliasTrace, ...] = ()
    alias_reference: ParserConfigReference | None = None


@dataclass(frozen=True, slots=True)
class BuildResult:
    status: BuildStatus
    mapping_input: MappingInput | None = field(default=None, repr=False)
    source_evidence: SourceEvidence | None = field(default=None, repr=False)
    trace: PreparationTrace | None = None
    issues: tuple[InputEvidenceIssue, ...] = ()

    def __post_init__(self) -> None:
        complete = (self.mapping_input, self.source_evidence, self.trace)
        if self.status is BuildStatus.BUILT:
            if any(item is None for item in complete):
                raise ValueError("Successful build requires input, evidence, and trace")
        elif any(item is not None for item in complete):
            raise ValueError("Failed build cannot expose partial output")
