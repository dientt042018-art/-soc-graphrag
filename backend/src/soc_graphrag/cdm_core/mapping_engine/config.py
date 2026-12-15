"""Load a mapping and preflight its declared execution plan."""

import re
from dataclasses import dataclass, field
from hashlib import sha256
from pathlib import Path
from typing import Literal

from ..schema_registry import SchemaRegistry
from .conditions import CompiledCondition
from .models import (
    ActivitySelector,
    ArrayRule,
    Condition,
    ConfigurationError,
    FieldRule,
    Issue,
    MappingConfig,
    MappingInput,
    MappingReference,
    TransformCall,
)
from .references import ReferenceStatus, SourceReference
from .schema_checks import SchemaChecks, TargetPath, claim, reserve, target_path
from .transform_catalog import (
    SCALAR_KINDS,
    TransformOutput,
    TransformSpecError,
    check_transform_chain,
    value_kind,
)
from .yaml_config import read_config

SCHEMA_VERSION = "1.7.0"  # The existing SchemaRegistry constructor only accepts 1.7.0.
_SEMVER = re.compile(
    r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)"
    r"(?:-([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?(?:\+[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?"
)
_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*")


@dataclass(frozen=True, slots=True)
class ConfigLimits:
    max_bytes: int = 256 * 1024
    max_depth: int = 32
    max_rules: int = 256

    def __post_init__(self):
        for limit in (self.max_bytes, self.max_depth, self.max_rules):
            if type(limit) is not int or limit <= 0:
                raise ValueError("Configuration limits must be positive integers")


@dataclass(frozen=True, slots=True)
class PreparedMapping:
    reference: MappingReference
    producer_type: str
    original_event_type: str
    conditions: tuple[CompiledCondition, ...]
    warnings: tuple[Issue, ...]
    state: Literal["draft", "approved"]
    _config_snapshot: str = field(repr=False)

    @property
    def config(self) -> MappingConfig:
        """Return a detached copy of the exact configuration used by preflight."""
        return MappingConfig.model_validate_json(self._config_snapshot)

    @property
    def references(self) -> tuple[MappingReference, ...]:
        """All concrete references; reference itself is the deterministic first one."""
        target = self.config.target
        if not isinstance(target.activity_id, ActivitySelector):
            return (self.reference,)
        return tuple(
            self.reference.model_copy(
                update={"activity_id": activity, "type_uid": target.class_uid * 100 + activity}
            )
            for activity in target.activity_ids
        )

    def select_reference(self, event: MappingInput) -> MappingReference:
        selector = self.config.target.activity_id
        if not isinstance(selector, ActivitySelector):
            return self.reference
        result = SourceReference.parse(selector.ref).resolve(event.parsed_record.data, {})
        if result.status is not ReferenceStatus.FOUND or type(result.value) is not str:
            raise ConfigurationError(
                "ACTIVITY_INPUT_INVALID", selector.ref, "Expected a source activity token"
            )
        if result.value not in selector.table:
            raise ConfigurationError(
                "ACTIVITY_UNMAPPED", selector.ref,
                "Source activity is not in the configured table",
            )
        activity = selector.table[result.value]
        return next(ref for ref in self.references if ref.activity_id == activity)


def load_config(
    path: str | Path, *, limits: ConfigLimits = ConfigLimits()
) -> MappingConfig:
    """Read a file and validate its YAML and model structure."""
    config, _ = _load(path, limits)
    return config


def _load(path: str | Path, limits: ConfigLimits) -> tuple[MappingConfig, bytes]:
    config, raw = read_config(Path(path), limits.max_bytes, limits.max_depth)
    rules = [*config.constants, *config.field_rules, *config.unmapped_policy.allow]
    rules.extend(
        item
        for rule in config.field_rules
        if isinstance(rule, ArrayRule)
        for item in rule.fields
    )
    if len(rules) > limits.max_rules:
        raise ConfigurationError(
            "CONFIG_RULE_LIMIT", str(path), f"Maximum rule count is {limits.max_rules}"
        )
    seen = set()
    for rule in rules:
        if not _ID.fullmatch(rule.id):
            raise ConfigurationError(
                "INVALID_RULE_ID", rule.id, "Expected a stable rule identifier"
            )
        if rule.id in seen:
            raise ConfigurationError(
                "DUPLICATE_RULE_ID", rule.id, "Rule IDs must be unique within a mapping"
            )
        seen.add(rule.id)
    return config, raw


def _reference(
    text: str, location: str, *, allow_item: bool = False
) -> SourceReference:
    try:
        return SourceReference.parse(text, allow_item=allow_item)
    except ValueError as error:
        raise ConfigurationError(
            "INVALID_SOURCE_REFERENCE", location, str(error)
        ) from error


def _conditions(
    specs: list[Condition],
    location: str,
    *,
    allow_item: bool = False,
) -> tuple[CompiledCondition, ...]:
    try:
        return tuple(
            CompiledCondition.from_spec(spec, allow_item=allow_item) for spec in specs
        )
    except ValueError as error:
        raise ConfigurationError(
            "INVALID_SOURCE_REFERENCE", location, str(error)
        ) from error


def _output(
    inputs: list[str],
    steps: list[TransformCall],
    location: str,
    *,
    allow_item: bool = False,
) -> TransformOutput:
    refs = [_reference(text, location, allow_item=allow_item) for text in inputs]
    shapes = tuple(_known_source_type(ref) for ref in refs)
    try:
        return check_transform_chain(steps, shapes)
    except TransformSpecError as error:
        raise ConfigurationError(error.code, location, str(error)) from error


def _known_source_type(reference: SourceReference) -> frozenset[str] | None:
    if reference.namespace == "provenance":
        return frozenset({"string"})
    if (reference.namespace in {"record", "context"} and not reference.segments) or (
        reference.namespace == "context"
        and reference.segments == ("trusted_time_context",)
    ):
        return frozenset({"object"})
    return None


def _check_array(rule: ArrayRule, owner: TargetPath, checks: SchemaChecks) -> None:
    source = _reference(rule.for_each, rule.id)
    shape = _known_source_type(source)
    expected = "object" if rule.singleton else "array"
    if shape is not None and expected not in shape:
        raise ConfigurationError(
            "INVALID_ARRAY_SOURCE", rule.id, f"for_each requires an {expected} source"
        )
    _conditions(rule.when, rule.id)
    leaf = checks.resolve(owner, rule.id)
    if leaf["array_paths"] != [rule.to] or not leaf["is_array"]:
        raise ConfigurationError(
            "INVALID_ARRAY_TARGET", rule.id, "Expected a top-level array dimension"
        )
    checks.register_array(owner)
    if rule.singleton and not leaf["is_object"]:
        raise ConfigurationError(
            "INVALID_ARRAY_TARGET", rule.id, "singleton requires an object array target"
        )

    if not leaf["is_object"] and (len(rule.fields) != 1 or rule.fields[0].to != "."):
        raise ConfigurationError(
            "INVALID_ARRAY_TARGET",
            rule.id,
            "A primitive array requires one item field with to: '.'",
        )
    item_writers: dict[TargetPath, str] = {}
    for item in rule.fields:
        _conditions(item.when, item.id, allow_item=True)
        output = _output(item.inputs, item.transforms, item.id, allow_item=True)
        for text in item.targets():
            path = owner + target_path(text, item.id) if leaf["is_object"] else owner
            claim(item_writers, path, item.id)
            resolved = checks.resolve(path, item.id)
            if resolved["array_paths"] != [rule.to]:
                raise ConfigurationError(
                    "INVALID_ARRAY_TARGET",
                    item.id,
                    "Nested array dimensions are unsupported",
                )
            checks.check_scalar(path, resolved, output, item.id, item_owner=owner)


def _check_writers(config: MappingConfig, checks: SchemaChecks) -> None:
    writers: dict[TargetPath, str] = {}
    for rule in [*config.constants, *config.field_rules]:
        targets = rule.targets() if isinstance(rule, FieldRule) else [rule.to]
        for text in targets:
            reserve(writers, target_path(text, rule.id), rule.id)

    for rule in config.constants:
        path = target_path(rule.to, rule.id)
        leaf = checks.resolve(path, rule.id)
        if leaf["array_paths"]:
            raise ConfigurationError(
                "INVALID_ARRAY_TARGET", rule.id, "Array targets require for_each"
            )
        output = TransformOutput(frozenset({value_kind(rule.value)}), (rule.value,))
        checks.check_scalar(path, leaf, output, rule.id, constant=True)

    for rule in config.field_rules:
        if isinstance(rule, ArrayRule):
            _check_array(rule, target_path(rule.to, rule.id), checks)
            continue
        _conditions(rule.when, rule.id)
        output = _output(rule.inputs, rule.transforms, rule.id)
        for text in rule.targets():
            path = target_path(text, rule.id)
            leaf = checks.resolve(path, rule.id)
            if leaf["array_paths"]:
                raise ConfigurationError(
                    "INVALID_ARRAY_TARGET", rule.id, "Array targets require for_each"
                )
            checks.check_scalar(path, leaf, output, rule.id)

    unmapped_keys = set()
    for rule in config.unmapped_policy.allow:
        if rule.key in unmapped_keys:
            raise ConfigurationError(
                "UNMAPPED_KEY_CONFLICT", rule.id, f"Duplicate unmapped key {rule.key!r}"
            )
        unmapped_keys.add(rule.key)
        output = _output([rule.from_ref], rule.transforms, rule.id)
        if output.kinds is not None and not output.kinds.issubset(
            SCALAR_KINDS | {"null"}
        ):
            raise ConfigurationError(
                "UNMAPPED_TYPE",
                rule.id,
                "An allowlist entry must produce a JSON scalar",
            )
    if unmapped_keys:
        field = checks.resolve(("unmapped",), "unmapped_policy")
        if field["object_type"] != "object" or field["is_array"]:
            raise ConfigurationError(
                "UNMAPPED_TYPE", "unmapped_policy", "Expected the OCSF generic object"
            )


class ConfigPreflight:
    def __init__(
        self,
        registry: SchemaRegistry | None = None,
        *,
        limits: ConfigLimits = ConfigLimits(),
    ):
        self.registry = SchemaRegistry() if registry is None else registry
        self.limits = limits

    def load(self, path: str | Path, *, allow_draft: bool = False) -> PreparedMapping:
        config, raw = _load(path, self.limits)
        identity = config.identity
        version = _SEMVER.fullmatch(identity.mapping_version)
        if version is None or (
            version[4]
            and any(
                part.isdigit() and len(part) > 1 and part.startswith("0")
                for part in version[4].split(".")
            )
        ):
            raise ConfigurationError(
                "INVALID_MAPPING_VERSION", str(path), "mapping_version must be SemVer"
            )
        if not _ID.fullmatch(identity.mapping_id):
            raise ConfigurationError(
                "INVALID_MAPPING_ID", str(path), "Expected a stable mapping identifier"
            )
        if identity.config_format_version != 1:
            raise ConfigurationError(
                "INVALID_FORMAT_VERSION", str(path), "Expected configuration format 1"
            )
        if identity.schema_version != SCHEMA_VERSION:
            raise ConfigurationError(
                "INVALID_SCHEMA_VERSION",
                str(path),
                f"Registry expects OCSF {SCHEMA_VERSION}",
            )
        if identity.state == "draft" and allow_draft is not True:
            raise ConfigurationError(
                "DRAFT_NOT_ALLOWED", str(path), "Draft requires allow_draft=True"
            )

        conditions = _conditions(config.match.when, "match.when")
        selector = config.target.activity_id
        if isinstance(selector, ActivitySelector):
            source = _reference(selector.ref, "target.activity_id.ref")
            if source.namespace != "record" or not source.segments:
                raise ConfigurationError(
                    "INVALID_ACTIVITY_SOURCE", selector.ref,
                    "Activity selector requires a record field",
                )
        checks = SchemaChecks(self.registry, config)
        _check_writers(config, checks)
        checks.check_coverage(config.quality_policy.required_targets)
        warnings = list(checks.warnings)
        if config.match.priority is not None:
            warnings.append(
                Issue(
                    code="PRIORITY_POLICY_ABSENT",
                    location="match.priority",
                    severity="warning",
                    mapping_id=identity.mapping_id,
                    message="P0 has no config-set policy for resolving priority",
                )
            )
        reference = MappingReference(
            mapping_id=identity.mapping_id,
            mapping_version=identity.mapping_version,
            config_format_version=identity.config_format_version,
            schema_version=identity.schema_version,
            config_sha256=sha256(raw).hexdigest(),
            class_uid=config.target.class_uid,
            activity_id=config.target.activity_ids[0],
            type_uid=checks.type_uid,
        )
        return PreparedMapping(
            reference=reference,
            producer_type=config.match.producer_type,
            original_event_type=config.match.original_event_type,
            conditions=conditions,
            warnings=tuple(warnings),
            state=identity.state,
            _config_snapshot=config.model_dump_json(by_alias=True, exclude_unset=True),
        )
