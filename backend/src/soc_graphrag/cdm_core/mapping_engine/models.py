"""Strict configuration and classification contracts."""

from typing import Annotated, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    StringConstraints,
    field_validator,
    model_validator,
)

type JsonScalar = str | bool | int | float | None
type NonBlank = Annotated[str, StringConstraints(pattern=r"\S")]
type TextList = Annotated[list[NonBlank], Field(min_length=1)]


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


class Identity(Contract):
    mapping_id: NonBlank
    mapping_version: NonBlank
    config_format_version: int
    schema_version: NonBlank
    state: Literal["draft", "approved"]


class Condition(Contract):
    ref: NonBlank
    op: Literal["eq", "in", "present"]
    value: JsonScalar = None
    values: list[JsonScalar] | None = None

    @model_validator(mode="after")
    def check_operand(self):
        provided = self.model_fields_set & {"value", "values"}
        expected = {"eq": {"value"}, "in": {"values"}, "present": set()}[self.op]
        if provided != expected or (self.op == "in" and self.values is None):
            raise ValueError(
                f"Invalid operand for {self.op}. Expected {sorted(expected)}"
            )
        return self


class Match(Contract):
    producer_type: NonBlank
    original_event_type: NonBlank
    when: list[Condition]
    priority: int | None = None

    @field_validator("priority")
    @classmethod
    def check_priority(cls, value):
        if value is None:
            raise ValueError("Priority must be an integer when supplied")
        return value


class Product(Contract):
    name: NonBlank
    vendor_name: NonBlank | None = None

    @field_validator("vendor_name")
    @classmethod
    def check_vendor(cls, value):
        if value is None:
            raise ValueError("Vendor name must be non-blank when supplied")
        return value


class ActivitySelector(Contract):
    ref: NonBlank
    table: Annotated[dict[NonBlank, int], Field(min_length=1)]


class Target(Contract):
    class_uid: int
    activity_id: int | ActivitySelector
    profiles: list[NonBlank]
    product: Product

    @property
    def activity_ids(self) -> tuple[int, ...]:
        if isinstance(self.activity_id, ActivitySelector):
            return tuple(sorted(set(self.activity_id.table.values())))
        return (self.activity_id,)


class Constant(Contract):
    id: NonBlank
    to: NonBlank
    value: JsonScalar


class TransformCall(Contract):
    name: NonBlank
    params: dict[str, JsonValue] = Field(default_factory=dict)


class FieldRule(Contract):
    id: NonBlank
    inputs: TextList
    to: NonBlank | TextList
    transforms: list[TransformCall] = Field(default_factory=list)
    when: list[Condition] = Field(default_factory=list)
    on_issue: Literal["omit", "block"] = "omit"

    def targets(self) -> list[str]:
        return [self.to] if isinstance(self.to, str) else self.to


class ArrayRule(Contract):
    id: NonBlank
    for_each: NonBlank
    singleton: bool = False
    to: NonBlank
    fields: Annotated[list[FieldRule], Field(min_length=1)]
    when: list[Condition] = Field(default_factory=list)
    on_issue: Literal["omit", "block"] = "omit"


class QualityPolicy(Contract):
    required_targets: list[NonBlank]


class UnmappedRule(Contract):
    id: NonBlank
    from_ref: NonBlank = Field(alias="from")
    key: NonBlank
    transforms: list[TransformCall] = Field(default_factory=list)


class UnmappedPolicy(Contract):
    default: Literal["raw_only"]
    allow: list[UnmappedRule]


class MappingConfig(Contract):
    identity: Identity
    match: Match
    target: Target
    constants: list[Constant]
    field_rules: list[FieldRule | ArrayRule]
    quality_policy: QualityPolicy
    unmapped_policy: UnmappedPolicy


class ParsedRecord(Contract):
    kind: Literal["physical_record", "logical_event"]
    data: dict[str, JsonValue]


class TrustedTimeContext(Contract):
    year: Annotated[int, Field(ge=1, le=9999)] | None = None
    utc_offset: NonBlank | None = None
    iana_zone: NonBlank | None = None
    fold: Annotated[int, Field(ge=0, le=1)] | None = None
    snapshot_time_iso8601: NonBlank | None = None

    @model_validator(mode="after")
    def check_zone_fields(self):
        if self.utc_offset is not None and self.iana_zone is not None:
            raise ValueError("Time context can specify one of utc_offset or iana_zone")
        return self


class SourceContext(Contract):
    environment_id: NonBlank
    source_id: NonBlank
    source_type: NonBlank
    producer_type: NonBlank | None = None
    original_event_type: NonBlank | None = None
    collector_type: NonBlank | None = None
    source_version: NonBlank | None = None
    trusted_time_context: TrustedTimeContext | None = None


type RawReference = NonBlank | Annotated[dict[str, JsonValue], Field(min_length=1)]


class Provenance(Contract):
    processing_run_id: NonBlank
    processing_unit_id: NonBlank
    raw_refs: Annotated[list[RawReference], Field(min_length=1)]


class MappingInput(Contract):
    parsed_record: ParsedRecord
    source_context: SourceContext
    provenance: Provenance


class Issue(Contract):
    model_config = ConfigDict(frozen=True)

    code: str
    location: str
    message: str
    severity: Literal["error", "warning"] = "error"
    mapping_id: str | None = None


class ConfigurationError(ValueError):
    def __init__(self, code: str, location: str, message: str):
        super().__init__(f"{code} at {location}: {message}")
        self.issue = Issue(code=code, location=location, message=message)


class MappingReference(Contract):
    model_config = ConfigDict(frozen=True)

    mapping_id: str
    mapping_version: str
    config_format_version: int
    schema_version: str
    config_sha256: str
    class_uid: int
    activity_id: int
    type_uid: int


class ClassificationResult(Contract):
    status: Literal[
        "CLASSIFIED", "SOURCE_UNVERIFIED", "NO_MATCH", "RULE_CONFLICT", "INPUT_INVALID"
    ]
    producer_type: str | None = None
    original_event_type: str | None = None
    candidate_mapping_ids: tuple[str, ...] = ()
    matched_mapping_ids: tuple[str, ...] = ()
    selected_mapping_ref: MappingReference | None = None
    mapping_version: str | None = None
    decision_reason: str
    issues: tuple[Issue, ...] = ()
