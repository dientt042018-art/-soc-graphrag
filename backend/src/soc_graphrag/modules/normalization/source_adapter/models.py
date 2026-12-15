from dataclasses import dataclass, field
from enum import StrEnum
from math import isfinite
from typing import Annotated, Literal, Self
from unicodedata import category
from uuid import UUID

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    JsonValue,
    PlainValidator,
    StringConstraints,
    field_validator,
    model_validator,
)
from pydantic_core import PydanticCustomError

from soc_graphrag.modules.raw_ingestion.models import RawRecord

from ..decoder.models import DecodeResult, PayloadKind
from .json_pointer import MAX_POINTER_CHARS, parse_pointer

ProfileId = Annotated[
    str,
    StringConstraints(strict=True, max_length=128, pattern=r"^[a-z0-9][a-z0-9._-]*$"),
]
ProfileVersion = Annotated[
    str,
    StringConstraints(
        strict=True, max_length=32, pattern=r"^(0|[1-9][0-9]*)(\.(0|[1-9][0-9]*)){0,2}$"
    ),
]
ProfileDigest = Annotated[
    str,
    StringConstraints(
        strict=True, min_length=64, max_length=64, pattern=r"^[a-f0-9]{64}$"
    ),
]
type JsonScalar = str | bool | int | float | None


def _source_hint(value: str) -> str:
    if not value.strip() or any(category(char) in {"Cc", "Cs"} for char in value):
        raise ValueError("Expected a nonblank source hint without control characters")
    return value


def _pointer(value: str) -> str:
    parse_pointer(value)
    return value


def _scalar(value: object) -> JsonScalar:
    if value is None or isinstance(value, (bool, int)):
        return value
    if isinstance(value, float) and isfinite(value):
        return value
    if isinstance(value, str):
        value.encode("utf-8")
        return value
    raise ValueError("Expected a finite JSON scalar")


SourceHint = Annotated[
    str,
    StringConstraints(strict=True, min_length=1, max_length=128),
    AfterValidator(_source_hint),
]
Pointer = Annotated[
    str,
    StringConstraints(strict=True, max_length=MAX_POINTER_CHARS),
    AfterValidator(_pointer),
]
Scalar = Annotated[
    JsonScalar, PlainValidator(_scalar, json_schema_input_type=JsonScalar)
]


class _ProfileModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)


class ProfileReference(_ProfileModel):
    profile_id: ProfileId
    version: ProfileVersion
    sha256: ProfileDigest


class ProfileSelectorConfig(_ProfileModel):
    producer_hint: SourceHint
    source_type_hint: SourceHint | None = None
    payload_kind: Literal[PayloadKind.JSON_OBJECT]
    log_type_hint: SourceHint | None = None


class AdaptationConfig(_ProfileModel):
    payload_pointer: Pointer
    output_kind: PayloadKind

    @model_validator(mode="after")
    def require_extraction(self) -> Self:
        if not self.payload_pointer:
            raise ValueError("Adaptation requires a non-root payload pointer")
        return self


class SourceProfile(_ProfileModel):
    schema_version: Literal[1]
    profile_id: ProfileId
    version: ProfileVersion
    selector: ProfileSelectorConfig
    adaptation: AdaptationConfig

    @field_validator("schema_version", mode="before")
    @classmethod
    def require_schema_version(cls, value: object) -> object:
        if type(value) is not int or value != 1:
            raise PydanticCustomError(
                "unsupported_profile_schema", "Expected profile schema version 1"
            )
        return value


class AdaptStatus(StrEnum):
    BYPASSED = "BYPASSED"
    ADAPTED = "ADAPTED"
    REJECTED = "REJECTED"
    CONFIGURATION_ERROR = "CONFIGURATION_ERROR"


class AdaptErrorCode(StrEnum):
    UPSTREAM_DECODE_FAILED = "UPSTREAM_DECODE_FAILED"
    PROFILE_AMBIGUOUS = "PROFILE_AMBIGUOUS"
    PAYLOAD_PATH_NOT_FOUND = "PAYLOAD_PATH_NOT_FOUND"
    PAYLOAD_KIND_MISMATCH = "PAYLOAD_KIND_MISMATCH"
    INVALID_ADAPTED_TEXT = "INVALID_ADAPTED_TEXT"


@dataclass(frozen=True, slots=True)
class AdaptedRecord:
    decoded: DecodeResult = field(repr=False)
    profile_reference: ProfileReference
    payload: dict[str, JsonValue] | str = field(repr=False)
    payload_kind: PayloadKind
    payload_pointer: str = field(repr=False)

    @property
    def raw_record(self) -> RawRecord:
        return self.decoded.raw_record

    @property
    def raw_record_id(self) -> UUID:
        return self.decoded.raw_record_id


@dataclass(frozen=True, slots=True)
class AdaptResult:
    status: AdaptStatus
    adapted_record: AdaptedRecord | None = None
    error_code: AdaptErrorCode | None = None
    decoded: DecodeResult | None = field(default=None, repr=False)

    def __post_init__(self) -> None:
        if self.status is AdaptStatus.BYPASSED:
            if (
                self.decoded is None
                or self.decoded.payload is None
                or self.adapted_record is not None
                or self.error_code is not None
            ):
                raise ValueError("Bypass requires the unchanged successful decode")
        elif self.status is AdaptStatus.ADAPTED:
            if (
                self.adapted_record is None
                or self.decoded is not None
                or self.error_code is not None
            ):
                raise ValueError("Successful adaptation requires a complete record")
        elif (
            self.adapted_record is not None
            or self.decoded is not None
            or self.error_code is None
        ):
            raise ValueError("Failed adaptation requires only an error code")
