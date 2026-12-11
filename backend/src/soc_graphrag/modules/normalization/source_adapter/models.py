from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from math import isfinite
from types import MappingProxyType
from typing import Annotated, Literal, Self
from unicodedata import category
from uuid import UUID

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    PlainValidator,
    StringConstraints,
    field_serializer,
    field_validator,
    model_validator,
)
from pydantic_core import PydanticCustomError

from soc_graphrag.modules.raw_ingestion.models import RawRecord

from ..decoder.models import DecodeResult, DecodeWarning, PayloadKind
from .json_pointer import MAX_POINTER_CHARS, parse_pointer

MAX_DETECTION_RULES = 64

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
    producer_hint: SourceHint | None = None
    source_type_hint: SourceHint | None = None
    payload_kind: PayloadKind

    @model_validator(mode="after")
    def require_source_hint(self) -> Self:
        if self.producer_hint is None and self.source_type_hint is None:
            raise ValueError("At least one source hint is required")
        return self


class DetectionConfig(_ProfileModel):
    required_paths: tuple[Pointer, ...] = Field(
        default=(), max_length=MAX_DETECTION_RULES
    )
    equals: Annotated[
        Mapping[Pointer, Scalar],
        Field(max_length=MAX_DETECTION_RULES),
        AfterValidator(MappingProxyType),
    ] = Field(default_factory=lambda: MappingProxyType({}))

    @model_validator(mode="after")
    def limit_rules(self) -> Self:
        if len(self.required_paths) + len(self.equals) > MAX_DETECTION_RULES:
            raise ValueError("Too many detection rules")
        return self

    @field_serializer("equals")
    def serialize_equals(
        self, rules: Mapping[str, JsonScalar]
    ) -> dict[str, JsonScalar]:
        return dict(rules)


class AdaptationConfig(_ProfileModel):
    payload_pointer: Pointer
    output_kind: PayloadKind


class ParserRoute(_ProfileModel):
    family: ProfileId
    parser_config_id: ProfileId | None = None


class SourceProfile(_ProfileModel):
    schema_version: Literal[1]
    profile_id: ProfileId
    version: ProfileVersion
    selector: ProfileSelectorConfig
    detection: DetectionConfig = Field(default_factory=DetectionConfig)
    adaptation: AdaptationConfig
    producer_candidate: SourceHint
    parser: ParserRoute

    @field_validator("schema_version", mode="before")
    @classmethod
    def require_schema_version(cls, value: object) -> object:
        if type(value) is not int or value != 1:
            raise PydanticCustomError(
                "unsupported_profile_schema", "Expected profile schema version 1"
            )
        return value

    @model_validator(mode="after")
    def validate_text_profile(self) -> Self:
        if self.selector.payload_kind is PayloadKind.TEXT:
            if self.detection.required_paths or self.detection.equals:
                raise ValueError("TEXT profiles cannot use JSON detection")
            if (
                self.adaptation.payload_pointer
                or self.adaptation.output_kind is not PayloadKind.TEXT
            ):
                raise ValueError("TEXT profiles must use root TEXT adaptation")
        return self


class ProfileSelectionStatus(StrEnum):
    SELECTED = "SELECTED"
    UPSTREAM_DECODE_FAILED = "UPSTREAM_DECODE_FAILED"
    PROFILE_NOT_FOUND = "PROFILE_NOT_FOUND"
    PAYLOAD_KIND_MISMATCH = "PAYLOAD_KIND_MISMATCH"
    STRUCTURE_MISMATCH = "STRUCTURE_MISMATCH"
    PROFILE_AMBIGUOUS = "PROFILE_AMBIGUOUS"


@dataclass(frozen=True, slots=True)
class SelectionEvidence:
    metadata_fields: tuple[Literal["producer_hint", "source_type_hint"], ...]
    payload_kind: PayloadKind
    required_paths_matched: int
    equals_matched: int


@dataclass(frozen=True, slots=True)
class ProfileSelectionResult:
    status: ProfileSelectionStatus
    profile_reference: ProfileReference | None = None
    evidence: SelectionEvidence | None = None

    @property
    def reason_code(self) -> ProfileSelectionStatus:
        return self.status


class AdaptStatus(StrEnum):
    ADAPTED = "ADAPTED"
    REJECTED = "REJECTED"


class AdaptStage(StrEnum):
    SELECTION = "SELECTION"
    ADAPTATION = "ADAPTATION"


class AdaptErrorCode(StrEnum):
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
    producer_candidate: str = field(repr=False)
    parser_route: ParserRoute
    selection_evidence: SelectionEvidence
    issues: tuple[DecodeWarning, ...] = ()

    @property
    def raw_record(self) -> RawRecord:
        return self.decoded.raw_record

    @property
    def raw_record_id(self) -> UUID:
        return self.decoded.raw_record_id


@dataclass(frozen=True, slots=True)
class AdaptResult:
    status: AdaptStatus
    stage: AdaptStage
    adapted_record: AdaptedRecord | None = None
    error_code: ProfileSelectionStatus | AdaptErrorCode | None = None

    def __post_init__(self) -> None:
        if self.status is AdaptStatus.ADAPTED:
            if (
                self.stage is not AdaptStage.ADAPTATION
                or self.adapted_record is None
                or self.error_code is not None
            ):
                raise ValueError("Successful adaptation requires a complete record")
        elif self.adapted_record is not None or self.error_code is None:
            raise ValueError("Failed adaptation requires an error code and no record")
