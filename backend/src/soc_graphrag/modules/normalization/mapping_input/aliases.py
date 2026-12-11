from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from typing import Literal, Self

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    ValidationError,
    model_validator,
)

from ..parsers.models import ParsedRecord, ParserConfigReference
from ..source_adapter.json_pointer import PointerResult, parse_pointer, resolve_pointer
from ..source_adapter.models import Pointer, ProfileId, ProfileVersion
from .models import AliasTrace

_ALIAS_PATH = Path(__file__).with_name("ansible_facts_aliases.json")


class AliasConfigurationError(ValueError):
    pass


class AliasConflict(ValueError):
    pass


class _AliasModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)


class AliasRule(_AliasModel):
    source: Pointer
    destination: Pointer


class AliasConfig(_AliasModel):
    config_id: ProfileId
    version: ProfileVersion
    profile_id: Literal["ansible.facts"]
    profile_version: ProfileVersion
    parser_config_id: Literal["ansible.facts.host"]
    parser_config_version: ProfileVersion
    layout: Literal["unprefixed-root-host-facts"]
    rules: tuple[AliasRule, ...] = Field(min_length=1, max_length=16)

    @model_validator(mode="after")
    def validate_routes(self) -> Self:
        destinations = sorted(rule.destination for rule in self.rules)
        if any(
            not rule.source.startswith("/")
            or rule.source.startswith("/ansible_")
            or not rule.destination.startswith("/ansible_")
            for rule in self.rules
        ) or any(
            left == right or right.startswith(left + "/")
            for left, right in zip(destinations, destinations[1:])
        ):
            raise ValueError(
                "Alias paths must be non-overlapping and scoped to their layout"
            )
        return self


@dataclass(frozen=True, slots=True)
class Aliases:
    config: AliasConfig
    reference: ParserConfigReference

    @classmethod
    def load(cls) -> Self:
        try:
            with _ALIAS_PATH.open("rb") as file:
                raw = file.read(16_385)
            if len(raw) > 16_384:
                raise AliasConfigurationError("Invalid Ansible alias configuration")
            config = AliasConfig.model_validate_json(raw)
        except (OSError, ValidationError):
            raise AliasConfigurationError(
                "Invalid Ansible alias configuration"
            ) from None
        return cls(
            config,
            ParserConfigReference(
                config_id=config.config_id,
                version=config.version,
                sha256=sha256(raw).hexdigest(),
            ),
        )

    def applies(self, record: ParsedRecord) -> bool:
        config = self.config
        profile = record.profile_reference
        parser_config = record.parser_config_reference
        return (
            (profile.profile_id, profile.version)
            == (config.profile_id, config.profile_version)
            and parser_config is not None
            and (parser_config.config_id, parser_config.version)
            == (config.parser_config_id, config.parser_config_version)
            and record.adapted.payload_pointer == ""
        )

    def apply(
        self, data: dict[str, JsonValue], raw_ref: dict[str, str]
    ) -> tuple[AliasTrace, ...]:
        trace = []
        for rule in self.config.rules:
            value = resolve_pointer(data, rule.source)
            if value is PointerResult.MISSING:
                continue

            action = _set_alias(data, parse_pointer(rule.destination), value)
            trace.append(
                AliasTrace(
                    rule.source, rule.destination, self.reference, raw_ref, action
                )
            )
        return tuple(trace)


def _same_json(left: JsonValue, right: JsonValue) -> bool:
    if type(left) is not type(right):
        return False
    if isinstance(left, dict):
        return left.keys() == right.keys() and all(
            _same_json(value, right[key]) for key, value in left.items()
        )
    if isinstance(left, list):
        return len(left) == len(right) and all(
            _same_json(a, b) for a, b in zip(left, right, strict=True)
        )
    return left == right


def _set_alias(
    data: dict[str, JsonValue],
    tokens: tuple[str, ...],
    value: JsonValue,
) -> Literal["copied", "matched"]:
    parent = data
    for token in tokens[:-1]:
        child = parent.setdefault(token, {})
        if not isinstance(child, dict):
            raise AliasConflict("Ansible alias conflicts with an existing field")
        parent = child

    leaf = tokens[-1]
    if leaf in parent:
        if not _same_json(value, parent[leaf]):
            raise AliasConflict("Ansible alias conflicts with an existing field")
        return "matched"
    parent[leaf] = value
    return "copied"
