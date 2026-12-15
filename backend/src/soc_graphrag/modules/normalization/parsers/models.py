from dataclasses import dataclass, field
from enum import StrEnum
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, JsonValue

from soc_graphrag.modules.raw_ingestion.models import RawRecord

from ..decoder.models import DecodeResult, DecodeWarning, PayloadKind
from ..source_adapter.models import (
    AdaptedRecord,
    ProfileDigest,
    ProfileId,
    ProfileReference,
    ProfileVersion,
)


class RecordKind(StrEnum):
    PHYSICAL_RECORD = "physical_record"
    LOGICAL_EVENT = "logical_event"


class ParseStatus(StrEnum):
    PARSED = "PARSED"
    REJECTED = "REJECTED"
    CONFIGURATION_ERROR = "CONFIGURATION_ERROR"


class ParseErrorCode(StrEnum):
    UPSTREAM_DECODE_FAILED = "UPSTREAM_DECODE_FAILED"
    PARSER_ROUTE_NOT_FOUND = "PARSER_ROUTE_NOT_FOUND"
    PARSER_ROUTE_AMBIGUOUS = "PARSER_ROUTE_AMBIGUOUS"
    UPSTREAM_ADAPTATION_FAILED = "UPSTREAM_ADAPTATION_FAILED"
    PARSER_NOT_FOUND = "PARSER_NOT_FOUND"
    PAYLOAD_KIND_MISMATCH = "PAYLOAD_KIND_MISMATCH"
    PARSER_CONFIG_NOT_FOUND = "PARSER_CONFIG_NOT_FOUND"
    PARSER_CONFIG_FAMILY_MISMATCH = "PARSER_CONFIG_FAMILY_MISMATCH"
    INVALID_RECORD_STRUCTURE = "INVALID_RECORD_STRUCTURE"
    UNSUPPORTED_RECORD_TYPE = "UNSUPPORTED_RECORD_TYPE"
    PARSE_FAILED = "PARSE_FAILED"
    AMBIGUOUS_PARSE_RULE = "AMBIGUOUS_PARSE_RULE"
    INVALID_CAPTURE_VALUE = "INVALID_CAPTURE_VALUE"
    TEXT_TOO_LARGE = "TEXT_TOO_LARGE"
    PARSE_TIMEOUT = "PARSE_TIMEOUT"


class ParserReference(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)

    family: ProfileId
    implementation_id: ProfileId
    version: ProfileVersion


class ParserConfigReference(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)

    config_id: ProfileId
    version: ProfileVersion
    sha256: ProfileDigest


@dataclass(frozen=True, slots=True)
class ParserRoute:
    producer: str
    log_type: str
    payload_kind: PayloadKind
    family: str
    parser_config_id: str | None
    mapping_source_type: str
    legacy_log_types: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class ParserRouteIssue:
    route: ParserRoute
    error_code: ParseErrorCode


@dataclass(frozen=True, slots=True)
class ParsingEvidence:
    matched_rules: tuple[str, ...] = ()
    original_event_type_rule: str | None = None
    field_refs: tuple[str, ...] = field(default=(), repr=False)


class ParseIssue(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)

    code: ProfileId


@dataclass(frozen=True, slots=True)
class ParseProvenance:
    raw_record_id: UUID
    payload_sha256: str
    payload_pointer: str = field(repr=False)


@dataclass(frozen=True, slots=True)
class ParsedRecord:
    decoded: DecodeResult = field(repr=False)
    data: dict[str, JsonValue] = field(repr=False)
    kind: RecordKind
    parser_reference: ParserReference
    evidence: ParsingEvidence
    original_event_type: str | None = field(default=None, repr=False)
    mapping_source_type: str | None = None
    adapted: AdaptedRecord | None = field(default=None, repr=False)
    parser_config_reference: ParserConfigReference | None = None
    issues: tuple[DecodeWarning | ParseIssue, ...] = ()

    @property
    def raw_record(self) -> RawRecord:
        return self.decoded.raw_record

    @property
    def raw_record_id(self) -> UUID:
        return self.decoded.raw_record_id

    @property
    def adaptation_reference(self) -> ProfileReference | None:
        return self.adapted.profile_reference if self.adapted is not None else None

    @property
    def provenance(self) -> ParseProvenance:
        return ParseProvenance(
            self.raw_record_id,
            self.raw_record.payload_sha256,
            self.adapted.payload_pointer if self.adapted is not None else "",
        )


@dataclass(frozen=True, slots=True)
class ParseResult:
    status: ParseStatus
    parsed_record: ParsedRecord | None = None
    error_code: ParseErrorCode | None = None

    def __post_init__(self) -> None:
        if self.status is ParseStatus.PARSED:
            if self.parsed_record is None or self.error_code is not None:
                raise ValueError("Successful parse requires a complete record")
        elif self.parsed_record is not None or self.error_code is None:
            raise ValueError("Failed parse requires an error code and no record")


@dataclass(frozen=True, slots=True)
class ParserOutput:
    data: dict[str, JsonValue] = field(repr=False)
    kind: RecordKind = RecordKind.PHYSICAL_RECORD
    original_event_type: str | None = field(default=None, repr=False)
    evidence: ParsingEvidence = field(default_factory=ParsingEvidence)
    issues: tuple[ParseIssue, ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(self.kind, RecordKind):
            raise ValueError("Parser output requires a valid record kind")
        if self.original_event_type is not None:
            rule = self.evidence.original_event_type_rule
            if (
                not self.original_event_type.strip()
                or not rule
                or rule not in self.evidence.matched_rules
            ):
                raise ValueError("Original event type requires a matched rule")


@dataclass(frozen=True, slots=True)
class ParserFailure:
    code: Literal[
        ParseErrorCode.INVALID_RECORD_STRUCTURE,
        ParseErrorCode.UNSUPPORTED_RECORD_TYPE,
        ParseErrorCode.PARSE_FAILED,
        ParseErrorCode.AMBIGUOUS_PARSE_RULE,
        ParseErrorCode.INVALID_CAPTURE_VALUE,
        ParseErrorCode.TEXT_TOO_LARGE,
        ParseErrorCode.PARSE_TIMEOUT,
    ]

    def __post_init__(self) -> None:
        if not isinstance(self.code, ParseErrorCode) or self.code not in (
            ParseErrorCode.INVALID_RECORD_STRUCTURE,
            ParseErrorCode.UNSUPPORTED_RECORD_TYPE,
            ParseErrorCode.PARSE_FAILED,
            ParseErrorCode.AMBIGUOUS_PARSE_RULE,
            ParseErrorCode.INVALID_CAPTURE_VALUE,
            ParseErrorCode.TEXT_TOO_LARGE,
            ParseErrorCode.PARSE_TIMEOUT,
        ):
            raise ValueError("Parser failure requires a data error code")
