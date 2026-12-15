from dataclasses import dataclass
from enum import StrEnum
from typing import Annotated, Literal
from uuid import UUID

from pydantic import UUID4, BaseModel, ConfigDict, Field, JsonValue, StringConstraints

from soc_graphrag.modules.acquisition.contracts import (
    ContentType,
    ContextHint,
    ExternalSourceId,
    LogTypeHint,
    MessageId,
    PayloadDigest,
    TimeContext,
    UtcTimestamp,
    Version,
)
from soc_graphrag.modules.acquisition.limits import MAX_RAW_PAYLOAD_BYTES

type KafkaHeaders = tuple[tuple[str, bytes | None], ...]
MAX_PARTITION = 2**31 - 1
MAX_OFFSET = 2**63 - 1
MAX_PAGE_SIZE = 100


class ReceiptOutcome(StrEnum):
    ARCHIVED = "ARCHIVED"
    DUPLICATE = "DUPLICATE"
    QUARANTINED = "QUARANTINED"


class PersistenceStatus(StrEnum):
    ARCHIVED = "ARCHIVED"
    DUPLICATE = "DUPLICATE"
    QUARANTINED = "QUARANTINED"
    ALREADY_PERSISTED = "ALREADY_PERSISTED"


class QuarantineReason(StrEnum):
    MALFORMED_ENVELOPE = "MALFORMED_ENVELOPE"
    INVALID_SOURCE_CONTEXT = "INVALID_SOURCE_CONTEXT"
    INVALID_PARTITION_KEY = "INVALID_PARTITION_KEY"
    MESSAGE_ID_CONFLICT = "MESSAGE_ID_CONFLICT"


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)


StreamToken = Annotated[str, StringConstraints(strict=True, min_length=1, max_length=256, pattern=r"^[!-~]+$")]
TopicName = Annotated[str, StringConstraints(strict=True, min_length=1, max_length=249, pattern=r"^[A-Za-z0-9._-]+$")]


class KafkaStreamIdentity(_Model):
    """Caller-verified cluster and topic incarnation. A topic name alone is insufficient."""

    cluster_id: StreamToken
    topic_incarnation: StreamToken


class KafkaCoordinates(_Model):
    stream: KafkaStreamIdentity
    topic: TopicName
    partition: int = Field(strict=True, ge=0, le=MAX_PARTITION)
    offset: int = Field(strict=True, ge=0, le=MAX_OFFSET)


class SourceSnapshot(_Model):
    environment_id: UUID4
    client_id: UUID4
    source_id: UUID4
    binding_id: UUID4
    credential_id: UUID4
    external_source_id: ExternalSourceId = Field(repr=False)
    producer_hint: ContextHint | None = Field(repr=False)
    source_type_hint: ContextHint | None = Field(repr=False)
    source_config: dict[str, JsonValue] = Field(repr=False)
    received_at: UtcTimestamp
    authorized_at: UtcTimestamp


class ReceiptMetadata(SourceSnapshot):
    envelope_version: Version
    contract_version: Version
    message_id: MessageId = Field(repr=False)
    content_type: ContentType = Field(repr=False)
    log_type_hint: LogTypeHint | None = Field(repr=False)
    payload_encoding: Literal["base64"]
    payload_size_bytes: int = Field(gt=0, le=MAX_RAW_PAYLOAD_BYTES)
    payload_sha256: PayloadDigest
    time_context: TimeContext | None = None


class RawRecord(_Model):
    raw_record_id: UUID4
    message_id: MessageId = Field(repr=False)
    contract_version: Version
    content_type: ContentType = Field(repr=False)
    log_type_hint: LogTypeHint | None = Field(repr=False)
    payload_encoding: Literal["base64"]
    raw_payload: bytes = Field(strict=True, repr=False)
    payload_size_bytes: int = Field(gt=0, le=MAX_RAW_PAYLOAD_BYTES)
    payload_sha256: PayloadDigest
    time_context: TimeContext | None = None
    source: SourceSnapshot
    archived_at: UtcTimestamp


class DeliveryReceipt(_Model):
    receipt_id: UUID4
    coordinates: KafkaCoordinates
    raw_record_id: UUID4 | None
    outcome: ReceiptOutcome
    fingerprint: PayloadDigest
    value_sha256: PayloadDigest | None
    metadata: ReceiptMetadata | None = Field(repr=False)
    processed_at: UtcTimestamp


class QuarantinedRecord(_Model):
    quarantine_id: UUID4
    receipt_id: UUID4
    reason: QuarantineReason
    existing_raw_record_id: UUID4 | None
    value_bytes: bytes | None = Field(repr=False)
    key_bytes: bytes | None = Field(repr=False)
    headers: KafkaHeaders | None = Field(repr=False)
    quarantined_at: UtcTimestamp


class ProcessingState(_Model):
    raw_record_id: UUID4
    status: Literal["PENDING", "PROCESSING", "COMPLETED", "RETRY_WAIT", "FAILED"]
    created_at: UtcTimestamp
    updated_at: UtcTimestamp
    processing_run_id: str | None = None
    processing_unit_id: str | None = None
    snapshot_sha256: PayloadDigest | None = None
    attempt_count: int = Field(default=0, ge=0)
    next_retry_at: UtcTimestamp | None = None
    stage: str | None = None
    diagnostics: tuple[str, ...] = ()
    quality_decision: Literal["NOT_EVALUATED", "READY", "HOLD", "RETRY"] = "NOT_EVALUATED"
    normalized_event_id: UUID | None = None


@dataclass(frozen=True, slots=True)
class PersistenceResult:
    status: PersistenceStatus
    receipt: DeliveryReceipt
    quarantine_id: UUID | None = None
    durable: bool = False
