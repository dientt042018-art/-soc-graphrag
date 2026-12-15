"""Resolve operator-approved producer evidence from a stored source snapshot."""

import json
from dataclasses import dataclass, field
from datetime import datetime
from hashlib import sha256
from typing import Annotated, Literal, Self

from pydantic import (
    UUID4,
    AwareDatetime,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    ValidationError,
    model_validator,
)

from ...raw_ingestion.models import RawRecord
from ..parsers.models import ParsedRecord, ParserConfigReference, ParserReference
from ..source_adapter.models import ProfileId
from .models import EvidenceRef, EvidenceScope, ProducerAttestation
from .source_context import approval_channel, event_type_for, match_channel

APPROVAL_KEY = "producer_attribution"


def _explicit_timestamp(value: object) -> object:
    if isinstance(value, datetime) or (isinstance(value, str) and "T" in value):
        return value
    raise ValueError("Approval timestamps require ISO 8601 with a timezone")


ApprovalTimestamp = Annotated[AwareDatetime, BeforeValidator(_explicit_timestamp)]


class ApprovedSourceConfiguration(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)

    policy_id: ProfileId
    revision: int = Field(strict=True, ge=1, le=2**31 - 1)
    producer_type: ProfileId
    source_channel: ProfileId
    environment_id: UUID4
    source_id: UUID4
    client_id: UUID4
    binding_id: UUID4
    parser_reference: ParserReference
    parser_config_reference: ParserConfigReference
    semantic_rule: ProfileId
    approval_reference: EvidenceRef = Field(repr=False)
    valid_from: ApprovalTimestamp
    valid_until: ApprovalTimestamp
    trust_basis: Literal["operator_approved_client_binding"]
    scope: Literal["development_replay", "production_source"]

    @model_validator(mode="after")
    def validate_approval(self) -> Self:
        if self.valid_from >= self.valid_until:
            raise ValueError("Approval validity window must have positive duration")
        if not approval_channel(
            source_type=self.source_channel,
            producer=self.producer_type,
            config=self.parser_config_reference,
            implementation=self.parser_reference,
            semantic_rule=self.semantic_rule,
        ):
            raise ValueError(
                "Approval must name a supported source channel and parser rule"
            )
        return self


class AppliedApproval(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)

    approval: ApprovedSourceConfiguration
    applied_at: ApprovalTimestamp

    @property
    def effective_from(self) -> datetime:
        return max(self.approval.valid_from, self.applied_at)

    def reference(self) -> str:
        approval = self.approval
        canonical = json.dumps(
            self.model_dump(mode="json"), sort_keys=True, separators=(",", ":")
        )
        digest = sha256(canonical.encode("utf-8")).hexdigest()
        return f"source-approval:{approval.policy_id}/{approval.revision}/{approval.scope}/{digest}"


@dataclass(frozen=True, slots=True)
class AttributionResult:
    attestation: ProducerAttestation | None = field(default=None, repr=False)
    diagnostic: str | None = None


def resolve_producer_attribution(
    record: ParsedRecord, raw: RawRecord
) -> AttributionResult:
    """Use only the archived config and parser evidence, independent of the current registry."""
    source = raw.source
    if APPROVAL_KEY not in source.source_config:
        return AttributionResult(diagnostic="PRODUCER_APPROVAL_MISSING")
    try:
        applied = AppliedApproval.model_validate(source.source_config[APPROVAL_KEY])
    except ValidationError:
        return AttributionResult(diagnostic="PRODUCER_APPROVAL_INVALID")

    approval = applied.approval
    if (
        approval.environment_id,
        approval.source_id,
        approval.client_id,
        approval.binding_id,
    ) != (source.environment_id, source.source_id, source.client_id, source.binding_id):
        return AttributionResult(diagnostic="PRODUCER_APPROVAL_SCOPE_MISMATCH")
    if not (
        applied.effective_from <= source.received_at < approval.valid_until
        and applied.effective_from <= source.authorized_at < approval.valid_until
    ):
        return AttributionResult(diagnostic="PRODUCER_APPROVAL_OUTSIDE_WINDOW")
    if (
        record.raw_record_id != raw.raw_record_id
        or record.raw_record.payload_sha256 != raw.payload_sha256
        or record.raw_record.source != source
        or sha256(raw.raw_payload).hexdigest() != raw.payload_sha256
    ):
        return AttributionResult(diagnostic="PRODUCER_APPROVAL_RAW_MISMATCH")

    channel = match_channel(record)
    event_type = event_type_for(record, channel) if channel is not None else None
    if (
        channel is None
        or event_type is None
        or approval.source_channel != channel.source_type
        or approval.producer_type != channel.producer
        or approval.producer_type != record.raw_record.source.producer_hint
        or approval.parser_reference != record.parser_reference
        or approval.parser_config_reference != record.parser_config_reference
        or approval.semantic_rule != record.evidence.original_event_type_rule
    ):
        return AttributionResult(diagnostic="PRODUCER_APPROVAL_PARSER_MISMATCH")
    return AttributionResult(
        ProducerAttestation(
            scope=EvidenceScope(
                environment_id=source.environment_id,
                source_id=source.source_id,
                binding_id=source.binding_id,
                raw_record_id=raw.raw_record_id,
                payload_sha256=raw.payload_sha256,
                valid_from=applied.effective_from,
                valid_until=approval.valid_until,
            ),
            origin="approved_configuration",
            producer_type=approval.producer_type,
            original_event_type=event_type,
            parser_config_reference=approval.parser_config_reference,
            semantic_rule=approval.semantic_rule,
            references=(approval.approval_reference, applied.reference()),
        )
    )
