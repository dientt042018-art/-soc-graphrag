import base64
import binascii
import hashlib
import json
import math
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Annotated, Literal, Self
from unicodedata import category
from uuid import UUID

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    JsonValue,
    ModelWrapValidatorHandler,
    PrivateAttr,
    StringConstraints,
    ValidationError,
    field_validator,
    model_validator,
)

from soc_graphrag.modules.source_registry.credentials import (
    InvalidCredentialFormat,
    parse_api_key,
)
from soc_graphrag.modules.source_registry.service_models import AuthorizedSourceContext

from . import limits


class ErrorCode(StrEnum):
    INVALID_CONTRACT = "invalid_contract"
    UNSUPPORTED_VERSION = "unsupported_version"
    INVALID_BASE64 = "invalid_base64"
    EMPTY_PAYLOAD = "empty_payload"
    PAYLOAD_TOO_LARGE = "payload_too_large"
    BODY_TOO_LARGE = "body_too_large"
    ENVELOPE_TOO_LARGE = "envelope_too_large"
    SOURCE_CONFIG_TOO_LARGE = "source_config_too_large"
    SOURCE_CONTEXT_MISMATCH = "source_context_mismatch"
    SERIALIZATION_FAILURE = "serialization_failure"
    PAYLOAD_INTEGRITY_MISMATCH = "payload_integrity_mismatch"


class IngestionError(Exception):
    """An ingestion failure with a fixed, safe-to-display error code."""

    def __init__(self, code: ErrorCode) -> None:
        self.code = code
        super().__init__(code.value)


class InvalidExternalJson(IngestionError):
    """The external wire document could not be parsed as strict JSON."""

    def __init__(self) -> None:
        super().__init__(ErrorCode.INVALID_CONTRACT)


@dataclass(frozen=True, slots=True)
class ValidatedPayload:
    raw: bytes = field(repr=False)
    sha256: str

    @property
    def size_bytes(self) -> int:
        return len(self.raw)


def validate_payload(encoded: str) -> ValidatedPayload:
    if not isinstance(encoded, str):
        raise IngestionError(ErrorCode.INVALID_CONTRACT)
    if not encoded:
        raise IngestionError(ErrorCode.EMPTY_PAYLOAD)
    if len(encoded) > limits.MAX_BASE64_CHARS:
        raise IngestionError(ErrorCode.PAYLOAD_TOO_LARGE)
    try:
        raw = base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError):
        raise IngestionError(ErrorCode.INVALID_BASE64) from None
    if len(raw) > limits.MAX_RAW_PAYLOAD_BYTES:
        raise IngestionError(ErrorCode.PAYLOAD_TOO_LARGE)
    if base64.b64encode(raw).decode("ascii") != encoded:
        raise IngestionError(ErrorCode.INVALID_BASE64)
    return ValidatedPayload(raw, hashlib.sha256(raw).hexdigest())


def _check_version(value: object) -> object:
    if isinstance(value, str) and value != "1.0":
        raise IngestionError(ErrorCode.UNSUPPORTED_VERSION)
    return value


def _valid_text(value: str) -> str:
    if any(category(char) in {"Cc", "Cs"} for char in value):
        raise IngestionError(ErrorCode.INVALID_CONTRACT)
    return value


def _nonblank_text(value: str) -> str:
    if not value.strip():
        raise IngestionError(ErrorCode.INVALID_CONTRACT)
    return _valid_text(value)


def _utc_timestamp(value: datetime) -> datetime:
    if value.utcoffset() != timedelta(0):
        raise IngestionError(ErrorCode.INVALID_CONTRACT)
    return value.astimezone(UTC)


Version = Annotated[Literal["1.0"], BeforeValidator(_check_version)]
MessageId = Annotated[
    str, StringConstraints(min_length=1, max_length=limits.MAX_MESSAGE_ID_CHARS), AfterValidator(_nonblank_text)
]
ExternalSourceId = Annotated[
    str, StringConstraints(min_length=1, max_length=limits.MAX_EXTERNAL_SOURCE_ID_CHARS), AfterValidator(_nonblank_text)
]
LogTypeHint = Annotated[str, StringConstraints(max_length=limits.MAX_LOG_TYPE_HINT_CHARS), AfterValidator(_valid_text)]
ContentType = Annotated[
    str, StringConstraints(min_length=1, max_length=limits.MAX_CONTENT_TYPE_CHARS), AfterValidator(_nonblank_text)
]
UtcTimestamp = Annotated[AwareDatetime, AfterValidator(_utc_timestamp)]
PayloadDigest = Annotated[str, StringConstraints(min_length=64, max_length=64, pattern=r"^[0-9a-f]{64}$")]


class TimeContext(BaseModel):
    """Calendar metadata supplied by the client authorized for this source."""

    model_config = ConfigDict(strict=True, frozen=True, extra="forbid", revalidate_instances="always")

    year: int = Field(ge=1, le=9999)
    utc_offset: str = Field(pattern=r"^[+-](?:[01][0-9]|2[0-3]):[0-5][0-9]\z")
    source_ref: str | None = Field(default=None, max_length=256, pattern=r"^[A-Za-z0-9_][A-Za-z0-9._/-]*\z")

_CREDENTIAL_CONFIG_KEYS = frozenset({
    "accesstoken", "apikey", "authenticationproof", "authorization", "authproof", "clientsecret",
    "credentialdigest", "credentials", "credentialsecret", "password", "proof", "refreshtoken", "secret",
    "secretdigest",
})


def _reject_api_key(value: str) -> str:
    try:
        parse_api_key(value)
    except InvalidCredentialFormat:
        return value
    raise IngestionError(ErrorCode.INVALID_CONTRACT)


ContextHint = Annotated[
    str, StringConstraints(max_length=limits.MAX_CONTEXT_HINT_CHARS), AfterValidator(_valid_text),
    AfterValidator(_reject_api_key),
]


def _encode_json(value: object) -> bytes:
    try:
        return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")
    except (TypeError, ValueError, RecursionError):
        raise IngestionError(ErrorCode.SERIALIZATION_FAILURE) from None


def validate_source_config(config: dict[str, JsonValue]) -> dict[str, JsonValue]:
    if len(_encode_json(config)) > limits.MAX_SOURCE_CONFIG_BYTES:
        raise IngestionError(ErrorCode.SOURCE_CONFIG_TOO_LARGE)

    pending: list[JsonValue] = [config]
    while pending:
        value = pending.pop()
        if isinstance(value, dict):
            for key, child in value.items():
                normalized = "".join(char for char in key.casefold() if char.isalnum())
                if normalized in _CREDENTIAL_CONFIG_KEYS:
                    raise IngestionError(ErrorCode.INVALID_CONTRACT)
                _reject_api_key(key)
                pending.append(child)
        elif isinstance(value, list):
            pending.extend(value)
        elif isinstance(value, str):
            _reject_api_key(value)
    return config


class _MessageFields(BaseModel):
    model_config = ConfigDict(
        strict=True, extra="forbid", frozen=True, hide_input_in_errors=True, revalidate_instances="always",
    )

    contract_version: Version
    message_id: MessageId = Field(repr=False)
    external_source_id: ExternalSourceId = Field(repr=False)
    log_type_hint: LogTypeHint | None = Field(repr=False)
    content_type: ContentType = Field(repr=False)
    payload_encoding: Literal["base64"]
    payload: str = Field(repr=False)
    time_context: TimeContext | None = None

    _validated_payload: ValidatedPayload = PrivateAttr()

    @model_validator(mode="after")
    def _check_payload(self) -> Self:
        self._validated_payload = validate_payload(self.payload)
        return self

    @model_validator(mode="wrap")
    @classmethod
    def _safe_validation(cls, value: object, handler: ModelWrapValidatorHandler[Self]) -> Self:
        try:
            return handler(value)
        except ValidationError:
            raise IngestionError(ErrorCode.INVALID_CONTRACT) from None

    @property
    def validated_payload(self) -> ValidatedPayload:
        return self._validated_payload


class ExternalMessage(_MessageFields):
    """One strict external ingestion message. The payload is opaque."""

    log_type_hint: LogTypeHint | None = Field(default=None, repr=False)


class InternalEnvelope(_MessageFields):
    """A versioned snapshot safe to hand to the Kafka producer adapter."""

    envelope_version: Version
    environment_id: UUID
    client_id: UUID
    source_id: UUID
    binding_id: UUID
    credential_id: UUID
    producer_hint: ContextHint | None = Field(repr=False)
    source_type_hint: ContextHint | None = Field(repr=False)
    source_config: dict[str, JsonValue] = Field(repr=False)
    received_at: UtcTimestamp
    authorized_at: UtcTimestamp
    payload_size_bytes: int = Field(gt=0, le=limits.MAX_RAW_PAYLOAD_BYTES)
    payload_sha256: PayloadDigest

    @field_validator("source_config")
    @classmethod
    def _check_source_config(cls, config: dict[str, JsonValue]) -> dict[str, JsonValue]:
        return validate_source_config(config)

    @model_validator(mode="after")
    def _check_integrity(self) -> Self:
        payload = self.validated_payload
        if payload.size_bytes != self.payload_size_bytes or payload.sha256 != self.payload_sha256:
            raise IngestionError(ErrorCode.PAYLOAD_INTEGRITY_MISMATCH)
        return self


def _unique_object(pairs: list[tuple[str, JsonValue]]) -> dict[str, JsonValue]:
    result: dict[str, JsonValue] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError
        result[key] = value
    return result


def _finite_number(token: str) -> float:
    number = float(token)
    if not math.isfinite(number):
        raise ValueError
    return number


def _load_json(data: bytes, error: ErrorCode) -> object:
    try:
        return json.loads(
            data.decode("utf-8"), object_pairs_hook=_unique_object,
            parse_constant=_finite_number, parse_float=_finite_number,
        )
    except (ValueError, RecursionError):
        raise IngestionError(error) from None


def validate_external_message(value: object) -> ExternalMessage:
    if not isinstance(value, dict):
        raise IngestionError(ErrorCode.INVALID_CONTRACT)
    return ExternalMessage.model_validate(value)


def parse_external_json(data: bytes) -> ExternalMessage:
    if len(data) > limits.MAX_HTTP_BODY_BYTES:
        raise IngestionError(ErrorCode.BODY_TOO_LARGE)
    try:
        value = _load_json(data, ErrorCode.INVALID_CONTRACT)
    except IngestionError:
        raise InvalidExternalJson() from None
    return validate_external_message(value)


def build_envelope(
    message: ExternalMessage, context: AuthorizedSourceContext, *, received_at: datetime,
) -> InternalEnvelope:
    if message.external_source_id != context.external_source_id:
        raise IngestionError(ErrorCode.SOURCE_CONTEXT_MISMATCH)
    try:
        source_config = context.source_config
    except (ValueError, RecursionError):
        raise IngestionError(ErrorCode.SERIALIZATION_FAILURE) from None

    return InternalEnvelope(
        **message.model_dump(),
        envelope_version="1.0",
        environment_id=context.environment_id,
        client_id=context.client_id,
        source_id=context.source_id,
        binding_id=context.binding_id,
        credential_id=context.credential_id,
        producer_hint=context.producer_hint,
        source_type_hint=context.source_type_hint,
        source_config=source_config,
        received_at=received_at,
        authorized_at=context.authorized_at,
        payload_size_bytes=message.validated_payload.size_bytes,
        payload_sha256=message.validated_payload.sha256,
    )


def serialize_envelope(envelope: InternalEnvelope) -> bytes:
    checked = InternalEnvelope.model_validate(envelope)
    absent_context = {"time_context"} if checked.time_context is None else None
    data = _encode_json(checked.model_dump(mode="json", exclude=absent_context))
    if len(data) > limits.MAX_ENVELOPE_BYTES:
        raise IngestionError(ErrorCode.ENVELOPE_TOO_LARGE)
    return data


def deserialize_envelope(data: bytes) -> InternalEnvelope:
    if len(data) > limits.MAX_ENVELOPE_BYTES:
        raise IngestionError(ErrorCode.ENVELOPE_TOO_LARGE)
    value = _load_json(data, ErrorCode.SERIALIZATION_FAILURE)
    if not isinstance(value, dict):
        raise IngestionError(ErrorCode.INVALID_CONTRACT)

    try:
        for name in ("environment_id", "client_id", "source_id", "binding_id", "credential_id"):
            identifier = value.get(name)
            if not isinstance(identifier, str):
                raise IngestionError(ErrorCode.INVALID_CONTRACT)
            value[name] = UUID(identifier)
        for name in ("received_at", "authorized_at"):
            timestamp = value.get(name)
            if not isinstance(timestamp, str):
                raise IngestionError(ErrorCode.INVALID_CONTRACT)
            value[name] = datetime.fromisoformat(timestamp)
    except ValueError:
        raise IngestionError(ErrorCode.INVALID_CONTRACT) from None
    return InternalEnvelope.model_validate(value)


def build_partition_key(environment_id: UUID, source_id: UUID) -> bytes:
    return f"{environment_id}:{source_id}".encode("utf-8")
