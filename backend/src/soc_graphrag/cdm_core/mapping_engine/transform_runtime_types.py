"""Input slots, read-only context, and execution results for P0 transforms."""

from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from types import MappingProxyType
from zoneinfo import ZoneInfo

from pydantic import JsonValue

from .models import MappingReference
from .references import ReferenceResult, ReferenceStatus


class InputState(StrEnum):
    VALUE = "VALUE"
    MISSING = "MISSING"
    NULL = "NULL"
    INVALID = "INVALID"


class TransformStatus(StrEnum):
    SUCCESS = "SUCCESS"
    MISSING = "MISSING"
    NULL = "NULL"
    INVALID = "INVALID"
    CONFLICT = "CONFLICT"
    TRANSFORM_ERROR = "TRANSFORM_ERROR"


class _NoValue:
    def __repr__(self) -> str:
        return "NO_VALUE"


NO_VALUE = _NoValue()


@dataclass(frozen=True, slots=True)
class TransformInput:
    position: int
    state: InputState
    value: JsonValue | _NoValue = field(default=NO_VALUE, repr=False)
    source_ref: str | None = None

    def __post_init__(self):
        if type(self.position) is not int or self.position < 0:
            raise ValueError("Input position must be a nonnegative integer")
        if not isinstance(self.state, InputState):
            raise ValueError("Invalid input state")
        if self.state is InputState.VALUE:
            valid = self.value is not None and self.value is not NO_VALUE
        elif self.state is InputState.NULL:
            valid = self.value is None
        else:
            valid = self.value is NO_VALUE
        if not valid:
            raise ValueError("Input state and value do not agree")

    @classmethod
    def from_value(
        cls, value: JsonValue, position: int = 0, source_ref: str | None = None
    ):
        return cls(
            position,
            InputState.NULL if value is None else InputState.VALUE,
            value,
            source_ref,
        )

    @classmethod
    def missing(cls, position: int = 0, source_ref: str | None = None):
        return cls(position, InputState.MISSING, source_ref=source_ref)

    @classmethod
    def invalid(cls, position: int = 0, source_ref: str | None = None):
        return cls(position, InputState.INVALID, source_ref=source_ref)

    @classmethod
    def from_reference(cls, result: ReferenceResult, position: int, source_ref: str):
        if result.status is ReferenceStatus.FOUND:
            return cls.from_value(result.value, position, source_ref)
        if result.status is ReferenceStatus.MISSING:
            return cls.missing(position, source_ref)
        return cls.invalid(position, source_ref)


def _freeze_json(value):
    if isinstance(value, Mapping):
        return MappingProxyType(
            {key: _freeze_json(item) for key, item in value.items()}
        )
    if isinstance(value, (list, tuple)):
        return tuple(_freeze_json(item) for item in value)
    if value is None or type(value) in (str, bool, int, float):
        return value
    raise TypeError("Transform context accepts only JSON data")


@dataclass(frozen=True, slots=True)
class TransformContext:
    producer_type: str | None = None
    source_id: str | None = None
    source_version: str | None = None
    trusted_time_context: Mapping[str, JsonValue] | None = field(
        default=None, repr=False
    )
    mapping_reference: MappingReference | None = None
    rule_id: str | None = None
    processing_metadata: Mapping[str, JsonValue] = field(
        default_factory=dict, repr=False
    )
    time_zones: Mapping[str, ZoneInfo] = field(default_factory=dict, repr=False)

    def __post_init__(self):
        if self.trusted_time_context is not None:
            if not isinstance(self.trusted_time_context, Mapping):
                raise TypeError("Trusted time context must be a mapping")
            object.__setattr__(
                self, "trusted_time_context", _freeze_json(self.trusted_time_context)
            )
        if not isinstance(self.processing_metadata, Mapping):
            raise TypeError("Processing metadata must be a mapping")
        object.__setattr__(
            self, "processing_metadata", _freeze_json(self.processing_metadata)
        )
        zones = dict(self.time_zones)
        if any(
            not isinstance(zone, ZoneInfo) or zone.key != key
            for key, zone in zones.items()
        ):
            raise ValueError(
                "IANA zones must be preloaded ZoneInfo objects indexed by their key"
            )
        object.__setattr__(self, "time_zones", MappingProxyType(zones))


@dataclass(frozen=True, slots=True)
class TransformIssue:
    code: str
    message: str
    input_position: int | None = None
    source_ref: str | None = None
    transform_id: str | None = None
    rule_id: str | None = None
    step: int | None = None
    exception_type: str | None = None


@dataclass(frozen=True, slots=True)
class TransformProvenance:
    input_position: int | None = None
    source_ref: str | None = None
    transform_id: str | None = None
    revision: str | None = None
    step: int | None = None


@dataclass(frozen=True, slots=True)
class TransformResult:
    status: TransformStatus
    value: JsonValue | _NoValue = field(default=NO_VALUE, repr=False)
    issues: tuple[TransformIssue, ...] = ()
    provenance: tuple[TransformProvenance, ...] = ()

    def __post_init__(self):
        if not isinstance(self.status, TransformStatus):
            raise ValueError("Invalid transform status")
        if self.status is TransformStatus.SUCCESS:
            if self.value is NO_VALUE or self.value is None:
                raise ValueError("A successful transform must produce a value")
        elif self.value is not NO_VALUE:
            raise ValueError("Only a successful transform may provide a value")

    @classmethod
    def success(cls, value: JsonValue, slot: TransformInput | None = None):
        provenance = (
            (TransformProvenance(slot.position, slot.source_ref),)
            if slot is not None
            else ()
        )
        return cls(TransformStatus.SUCCESS, value, provenance=provenance)

    @classmethod
    def failure(
        cls,
        status: TransformStatus,
        code: str,
        message: str,
        slot: TransformInput | None = None,
    ):
        position, ref = (
            (slot.position, slot.source_ref) if slot is not None else (None, None)
        )
        provenance = (TransformProvenance(position, ref),) if slot is not None else ()
        return cls(
            status,
            issues=(TransformIssue(code, message, position, ref),),
            provenance=provenance,
        )

    @classmethod
    def from_unavailable_input(cls, slot: TransformInput):
        status, code, message = {
            InputState.MISSING: (
                TransformStatus.MISSING,
                "INPUT_MISSING",
                "Input value is missing",
            ),
            InputState.NULL: (
                TransformStatus.NULL,
                "INPUT_NULL",
                "Input value is null",
            ),
            InputState.INVALID: (
                TransformStatus.INVALID,
                "INVALID_INPUT",
                "Input could not be resolved or is not JSON",
            ),
        }[slot.state]
        return cls.failure(status, code, message, slot)
