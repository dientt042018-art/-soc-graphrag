from enum import StrEnum
from typing import Annotated, Literal, Self

import regex
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    PrivateAttr,
    StringConstraints,
    field_validator,
    model_validator,
)

from ..source_adapter.models import Pointer, ProfileId, ProfileVersion, Scalar
from .models import RecordKind

MAX_STRUCTURED_CHECKS = 64
MAX_TEXT_RULES = 32
MAX_CAPTURES = 32
MAX_CONSTANTS = 32
MAX_PATTERN_CHARS = 1_024

FieldName = Annotated[
    str,
    StringConstraints(strict=True, max_length=128, pattern=r"^[A-Za-z_][A-Za-z0-9_]*$"),
]
Pattern = Annotated[
    str, StringConstraints(strict=True, min_length=1, max_length=MAX_PATTERN_CHARS)
]


class ConfigModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)


class ParserConfig(ConfigModel):
    """Common envelope for a registered family-specific config model."""

    schema_version: Literal[1]
    config_id: ProfileId
    version: ProfileVersion
    family: ProfileId
    record_kind: RecordKind

    @field_validator("schema_version", mode="before")
    @classmethod
    def require_schema_version(cls, value: object) -> object:
        if type(value) is not int or value != 1:
            raise ValueError("Expected parser config schema version 1")
        return value


class JsonType(StrEnum):
    OBJECT = "object"
    ARRAY = "array"
    STRING = "string"
    INTEGER = "integer"
    NUMBER = "number"
    BOOLEAN = "boolean"
    NULL = "null"


class RequiredPath(ConfigModel):
    pointer: Pointer
    value_type: JsonType


class ScalarEquality(ConfigModel):
    pointer: Pointer
    value: Scalar


def _scalar_type(value: object) -> JsonType:
    return {
        str: JsonType.STRING,
        int: JsonType.INTEGER,
        float: JsonType.NUMBER,
        bool: JsonType.BOOLEAN,
        type(None): JsonType.NULL,
    }[type(value)]


class StructuredRules(ConfigModel):
    rule_id: ProfileId
    required_paths: tuple[RequiredPath, ...] = Field(
        default=(), max_length=MAX_STRUCTURED_CHECKS
    )
    equals: tuple[ScalarEquality, ...] = Field(
        default=(), max_length=MAX_STRUCTURED_CHECKS
    )
    original_event_type: ProfileId | None = None

    @model_validator(mode="after")
    def validate_checks(self) -> Self:
        count = len(self.required_paths) + len(self.equals)
        if count > MAX_STRUCTURED_CHECKS:
            raise ValueError("Too many structured checks")
        if self.original_event_type is not None and count == 0:
            raise ValueError("Original event type requires a check")

        required = {check.pointer: check.value_type for check in self.required_paths}
        if len(required) != len(self.required_paths) or len(
            {check.pointer for check in self.equals}
        ) != len(self.equals):
            raise ValueError("Duplicate pointer within a structured check list")
        for check in self.equals:
            expected = required.get(check.pointer)
            actual = _scalar_type(check.value)
            if (
                expected is not None
                and expected is not actual
                and not (expected is JsonType.NUMBER and actual is JsonType.INTEGER)
            ):
                raise ValueError("Equality value conflicts with declared path type")
        return self


class StructuredParserConfig(ParserConfig):
    family: Literal["structured"]
    rules: StructuredRules


class CaptureField(ConfigModel):
    group: FieldName
    output_field: FieldName
    value_type: Literal["string", "integer"]


class ConstantField(ConfigModel):
    output_field: FieldName
    value: Scalar


class TextRule(ConfigModel):
    rule_id: ProfileId
    pattern: Pattern
    captures: tuple[CaptureField, ...] = Field(default=(), max_length=MAX_CAPTURES)
    required_groups: tuple[FieldName, ...] = Field(default=(), max_length=MAX_CAPTURES)
    constants: tuple[ConstantField, ...] = Field(default=(), max_length=MAX_CONSTANTS)
    original_event_type: ProfileId | None = None
    _compiled_pattern: regex.Pattern[str] = PrivateAttr()

    @property
    def compiled_pattern(self) -> regex.Pattern[str]:
        return self._compiled_pattern

    @model_validator(mode="after")
    def validate_pattern_and_fields(self) -> Self:
        try:
            self.pattern.encode("utf-8")
            pattern = regex.compile(self.pattern, flags=regex.VERSION0)
        except (regex.error, ValueError, OverflowError, RecursionError):
            raise ValueError("Invalid text pattern") from None
        if pattern.groups > MAX_CAPTURES or pattern.groups != len(pattern.groupindex):
            raise ValueError("Text pattern must use bounded named captures")

        groups = {capture.group for capture in self.captures}
        if len(groups) != len(self.captures) or groups != pattern.groupindex.keys():
            raise ValueError("Capture declarations must match the pattern groups")
        if len(set(self.required_groups)) != len(
            self.required_groups
        ) or not groups.issuperset(self.required_groups):
            raise ValueError("Required groups must be unique declared captures")

        outputs = [capture.output_field for capture in self.captures]
        outputs.extend(constant.output_field for constant in self.constants)
        if len(set(outputs)) != len(outputs):
            raise ValueError("Text rule has conflicting output fields")
        self._compiled_pattern = pattern
        return self


class TextParserConfig(ParserConfig):
    family: Literal["text"]
    rules: tuple[TextRule, ...] = Field(min_length=1, max_length=MAX_TEXT_RULES)

    @model_validator(mode="after")
    def unique_rule_ids(self) -> Self:
        if len({rule.rule_id for rule in self.rules}) != len(self.rules):
            raise ValueError("Duplicate text rule ID")
        return self


class KeyValueParserConfig(ParserConfig):
    family: Literal["key_value"]
    rule_id: ProfileId
    event_types: tuple[ProfileId, ...] = Field(min_length=1, max_length=32)

    @model_validator(mode="after")
    def unique_event_types(self) -> Self:
        if len(set(self.event_types)) != len(self.event_types):
            raise ValueError("Duplicate key-value event type")
        return self
