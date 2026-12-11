from dataclasses import dataclass, field
from enum import StrEnum
from uuid import UUID

from pydantic import JsonValue

from soc_graphrag.modules.raw_ingestion.models import RawRecord


class PayloadKind(StrEnum):
    JSON_OBJECT = "JSON_OBJECT"
    TEXT = "TEXT"


class DecodeStatus(StrEnum):
    DECODED = "DECODED"
    REJECTED = "REJECTED"
    UNSUPPORTED = "UNSUPPORTED"
    INTEGRITY_ERROR = "INTEGRITY_ERROR"


class DecodeErrorCode(StrEnum):
    INVALID_CONTENT_TYPE = "INVALID_CONTENT_TYPE"
    UNSUPPORTED_MEDIA_TYPE = "UNSUPPORTED_MEDIA_TYPE"
    UNSUPPORTED_CHARSET = "UNSUPPORTED_CHARSET"
    INVALID_ENCODING = "INVALID_ENCODING"
    EMPTY_PAYLOAD = "EMPTY_PAYLOAD"
    PAYLOAD_TOO_LARGE = "PAYLOAD_TOO_LARGE"
    PAYLOAD_INTEGRITY_MISMATCH = "PAYLOAD_INTEGRITY_MISMATCH"
    INVALID_JSON = "INVALID_JSON"
    DUPLICATE_JSON_KEY = "DUPLICATE_JSON_KEY"
    UNSUPPORTED_JSON_ROOT = "UNSUPPORTED_JSON_ROOT"
    JSON_LIMIT_EXCEEDED = "JSON_LIMIT_EXCEEDED"
    INVALID_TEXT = "INVALID_TEXT"


class DecodeWarning(StrEnum):
    UTF8_BOM_REMOVED = "UTF8_BOM_REMOVED"


@dataclass(frozen=True, slots=True)
class DecodedPayload:
    kind: PayloadKind
    value: dict[str, JsonValue] | str = field(repr=False)

    def __post_init__(self) -> None:
        if self.kind is PayloadKind.JSON_OBJECT and isinstance(self.value, dict):
            return
        if self.kind is PayloadKind.TEXT and isinstance(self.value, str):
            return
        raise ValueError("Decoded value does not match its payload kind")


@dataclass(frozen=True, slots=True)
class DecodeResult:
    raw_record: RawRecord = field(repr=False)
    status: DecodeStatus
    payload: DecodedPayload | None = None
    error_code: DecodeErrorCode | None = None
    warnings: tuple[DecodeWarning, ...] = ()

    def __post_init__(self) -> None:
        if self.status is DecodeStatus.DECODED:
            if self.payload is None or self.error_code is not None:
                raise ValueError("A decoded result requires a payload and no error")
        elif self.payload is not None or self.error_code is None or self.warnings:
            raise ValueError("A failed decode requires only an error code")

    @property
    def raw_record_id(self) -> UUID:
        return self.raw_record.raw_record_id
