"""Assemble a Candidate OCSF Event from a committable Mapping Runtime result."""

from copy import deepcopy
from dataclasses import dataclass, field
from enum import StrEnum
from math import isfinite
from typing import Literal

from pydantic import JsonValue, ValidationError

from ..schema_registry import SchemaRegistry
from .classification import RuleIndex
from .config import SCHEMA_VERSION
from .models import (
    ActivitySelector,
    ArrayRule,
    ConfigurationError,
    FieldRule,
    MappingConfig,
    MappingReference,
)
from .reporting import (
    MappingExecutionResult,
    MappingProvenance,
    MappingStatus,
    StagedWrite,
    UnmappedEntry,
)
from .schema_checks import SchemaChecks, TargetPath, reserve, target_path
from .transform_catalog import TransformOutput, value_kind


class EventBuildStatus(StrEnum):
    BUILT = "BUILT"
    REJECTED = "REJECTED"


@dataclass(frozen=True, slots=True)
class EventBuildIssue:
    code: str
    reason: str
    target_path: str | None = None
    rule_id: str | None = None
    item_index: int | None = None


@dataclass(frozen=True, slots=True)
class EventBuildProvenance(MappingProvenance):
    mapping_ref: MappingReference | None

    @property
    def config_sha256(self) -> str | None:
        return self.mapping_ref.config_sha256 if self.mapping_ref is not None else None

    @property
    def schema_version(self) -> str | None:
        return self.mapping_ref.schema_version if self.mapping_ref is not None else None


@dataclass(frozen=True, slots=True)
class EventBuildResult:
    candidate_event: dict[str, JsonValue] | None = field(repr=False)
    event_build_status: EventBuildStatus
    event_build_issues: tuple[EventBuildIssue, ...]
    mapping_result: MappingExecutionResult | None = field(repr=False)
    provenance: EventBuildProvenance | None = field(repr=False)
    schema_validation_status: Literal["NOT_RUN"] = field(default="NOT_RUN", init=False)
    evidence_quality_status: Literal["NOT_ASSESSED"] = field(
        default="NOT_ASSESSED", init=False
    )

    @property
    def mapping_ref(self) -> MappingReference | None:
        return (
            self.mapping_result.mapping_ref if self.mapping_result is not None else None
        )

    @property
    def mapping_status(self) -> MappingStatus | None:
        return self.mapping_result.status if self.mapping_result is not None else None

    @property
    def mapping_issues(self):
        return (
            self.mapping_result.mapping_issues
            if self.mapping_result is not None
            else ()
        )

    @property
    def unmapped_tracking(self):
        return (
            self.mapping_result.unmapped_tracking
            if self.mapping_result is not None
            else ()
        )

    @property
    def processing_status(self) -> Literal["PENDING_VALIDATION", "HOLD"]:
        return (
            "PENDING_VALIDATION"
            if self.event_build_status is EventBuildStatus.BUILT
            else "HOLD"
        )


class _BuildFailure(ValueError):
    def __init__(self, code, reason, target_path=None, rule_id=None, item_index=None):
        super().__init__(reason)
        self.issue = EventBuildIssue(code, reason, target_path, rule_id, item_index)


def _scalar_kind(value: JsonValue) -> str | None:
    if (
        value is None
        or type(value) in (str, bool, int)
        or (type(value) is float and isfinite(value))
    ):
        return value_kind(value)
    return None


def _provenance(result: MappingExecutionResult) -> EventBuildProvenance | None:
    source = result.provenance
    if not isinstance(source, MappingProvenance):
        return None
    ref = (
        result.mapping_ref if isinstance(result.mapping_ref, MappingReference) else None
    )
    return EventBuildProvenance(
        processing_run_id=source.processing_run_id,
        processing_unit_id=source.processing_unit_id,
        environment_id=source.environment_id,
        source_id=source.source_id,
        raw_refs=deepcopy(source.raw_refs),
        transform_revisions=source.transform_revisions,
        mapping_ref=ref,
    )


def _write_paths(result: MappingExecutionResult, config: MappingConfig):
    """Check writer exclusivity first, then compare the writers with the prepared plan."""
    claims: dict[TargetPath, str] = {}
    paths = []
    for write in result.staged_writes:
        if (
            not isinstance(write, StagedWrite)
            or type(write.target_path) is not str
            or type(write.rule_id) is not str
        ):
            raise _BuildFailure(
                "INVALID_STAGED_WRITE",
                "Expected a staged write with a path and rule ID",
            )
        try:
            path = target_path(write.target_path, write.rule_id)
            reserve(claims, path, write.rule_id)
        except ConfigurationError as error:
            raise _BuildFailure(
                error.issue.code, error.issue.message, write.target_path, write.rule_id
            ) from error
        paths.append((path, write))

    rules = {
        rule.id: set(rule.targets()) if isinstance(rule, FieldRule) else {rule.to}
        for rule in (*config.constants, *config.field_rules)
    }
    for _, write in paths:
        if write.target_path not in rules.get(write.rule_id, ()):
            raise _BuildFailure(
                "UNPLANNED_TARGET",
                "The prepared rule has no writer for this target",
                write.target_path,
                write.rule_id,
            )
    return paths


def _build_unmapped(entries: tuple[UnmappedEntry, ...], config: MappingConfig) -> dict:
    allowed = {
        (rule.id, rule.key, rule.from_ref) for rule in config.unmapped_policy.allow
    }
    unmapped = {}
    for entry in entries:
        if not isinstance(entry, UnmappedEntry) or any(
            type(part) is not str
            for part in (
                entry.key,
                entry.rule_id,
                entry.source_ref,
            )
        ):
            raise _BuildFailure(
                "INVALID_UNMAPPED_ENTRY",
                "Expected a structured unmapped entry",
                "unmapped",
            )
        if entry.key in unmapped:
            raise _BuildFailure(
                "UNMAPPED_KEY_CONFLICT",
                "The unmapped key occurs more than once",
                "unmapped",
                entry.rule_id,
            )
        if (entry.rule_id, entry.key, entry.source_ref) not in allowed:
            raise _BuildFailure(
                "UNPLANNED_UNMAPPED_ENTRY",
                "The entry does not match the prepared allowlist",
                "unmapped",
                entry.rule_id,
            )
        if _scalar_kind(entry.value) is None:
            raise _BuildFailure(
                "UNMAPPED_TYPE",
                "An unmapped entry must contain a JSON scalar",
                "unmapped",
                entry.rule_id,
            )
        unmapped[entry.key] = entry.value
    return unmapped


@dataclass(frozen=True, slots=True)
class _ArrayPlan:
    rule_id: str
    fields: frozenset[TargetPath]
    parents: frozenset[TargetPath]

    @classmethod
    def from_rule(cls, rule: ArrayRule):
        owner = target_path(rule.to, rule.id)
        leaves = frozenset(
            owner if text == "." else owner + target_path(text, field.id)
            for field in rule.fields
            for text in field.targets()
        )
        parents = frozenset(
            path[:depth]
            for path in leaves
            for depth in range(len(owner) + 1, len(path))
        )
        return cls(rule.id, leaves, parents)


class _Structure:
    def __init__(self, checks: SchemaChecks, config: MappingConfig):
        self.checks = checks
        self.arrays = {
            tuple(rule.to.split(".")): _ArrayPlan.from_rule(rule)
            for rule in config.field_rules
            if isinstance(rule, ArrayRule)
        }

    def check_object(
        self,
        obj,
        attributes,
        path: TargetPath = (),
        *,
        plan: _ArrayPlan | None = None,
        index: int | None = None,
    ):
        for key, attr in attributes.items():
            profiles = attr.get("profiles", ())
            active = not profiles or not self.checks.profiles.isdisjoint(profiles)
            if active and attr["requirement"] == "required" and obj.get(key) is None:
                raise _BuildFailure(
                    "REQUIRED_EVENT_FIELD",
                    "A required OCSF field is missing or null",
                    ".".join((*path, key)),
                    plan.rule_id if plan else None,
                    index,
                )

        for key, value in obj.items():
            if type(key) is not str:
                raise _BuildFailure(
                    "INVALID_OBJECT_KEY",
                    "OCSF object keys must be strings",
                    ".".join(path),
                    plan.rule_id if plan else None,
                    index,
                )
            child = (*path, key)
            text = ".".join(child)
            try:
                # Check the literal key as well, so a name containing a dot cannot stand in for nested objects.
                if key not in attributes:
                    raise _BuildFailure(
                        "UNKNOWN_TARGET_PATH",
                        "An object key is absent from the OCSF schema",
                        text,
                        plan.rule_id if plan else None,
                        index,
                    )
                leaf = self.checks.resolve(child, text)
                if plan and child not in (
                    plan.parents if leaf["is_object"] else plan.fields
                ):
                    raise _BuildFailure(
                        "UNPLANNED_TARGET",
                        "The array item field has no prepared writer",
                        text,
                        plan.rule_id,
                        index,
                    )
                if leaf["is_array"]:
                    if plan:
                        raise _BuildFailure(
                            "INVALID_ARRAY_TARGET",
                            "An item cannot contain a second array dimension",
                            text,
                            plan.rule_id,
                            index,
                        )
                    self._check_array(value, child, leaf)
                elif child == ("unmapped",):
                    if leaf["object_type"] != "object":
                        raise _BuildFailure(
                            "UNMAPPED_TYPE", "Expected an OCSF generic object", text
                        )
                else:
                    self._check_value(value, child, leaf, plan=plan, index=index)
            except ConfigurationError as error:
                raise _BuildFailure(
                    error.issue.code,
                    error.issue.message,
                    text,
                    plan.rule_id if plan else None,
                    index,
                ) from error

    def _check_array(self, value, path: TargetPath, leaf: dict):
        text = ".".join(path)
        plan = self.arrays.get(path)
        if plan is None and path != ("metadata", "profiles"):
            raise _BuildFailure(
                "INVALID_ARRAY_TARGET",
                "Only the configured array owner may supply a staged array",
                text,
            )
        if type(value) is not list:
            raise _BuildFailure(
                "ARRAY_TYPE",
                "Expected a complete staged array",
                text,
                plan.rule_id if plan else None,
            )
        for index, item in enumerate(value):
            try:
                self._check_value(item, path, leaf, plan=plan, index=index)
            except ConfigurationError as error:
                raise _BuildFailure(
                    error.issue.code,
                    error.issue.message,
                    text,
                    plan.rule_id if plan else None,
                    index,
                ) from error

    def _check_value(self, value, path: TargetPath, leaf: dict, *, plan, index):
        text = ".".join(path)
        if leaf["is_object"]:
            if type(value) is not dict or not value:
                raise _BuildFailure(
                    "OBJECT_TYPE",
                    "Expected a nonempty OCSF object",
                    text,
                    plan.rule_id if plan else None,
                    index,
                )
            attrs = self.checks.registry.get_object(leaf["object_type"])["attributes"]
            self.check_object(value, attrs, path, plan=plan, index=index)
            return
        kind = _scalar_kind(value)
        if kind is None:
            raise _BuildFailure(
                "TARGET_TYPE",
                "Expected a JSON scalar at this target",
                text,
                plan.rule_id if plan else None,
                index,
            )
        self.checks.check_scalar(path, leaf, TransformOutput(frozenset({kind})), text)


class EventBuilder:
    def __init__(self, index: RuleIndex, registry: SchemaRegistry | None = None):
        self.index = index
        self.registry = SchemaRegistry() if registry is None else registry

    def build(self, result: MappingExecutionResult) -> EventBuildResult:
        if not isinstance(result, MappingExecutionResult):
            issue = EventBuildIssue(
                "INVALID_MAPPING_RESULT", "Expected a MappingExecutionResult"
            )
            return EventBuildResult(
                None, EventBuildStatus.REJECTED, (issue,), None, None
            )
        provenance = _provenance(result)
        try:
            candidate = self._candidate(result, provenance)
        except _BuildFailure as error:
            return EventBuildResult(
                None, EventBuildStatus.REJECTED, (error.issue,), result, provenance
            )
        except ConfigurationError as error:
            issue = EventBuildIssue(
                error.issue.code, error.issue.message, error.issue.location
            )
            return EventBuildResult(
                None, EventBuildStatus.REJECTED, (issue,), result, provenance
            )
        return EventBuildResult(
            candidate, EventBuildStatus.BUILT, (), result, provenance
        )

    def _candidate(self, result, provenance):
        if result.committable is not True or result.status is not MappingStatus.MAPPED:
            raise _BuildFailure(
                "MAPPING_NOT_COMMITTABLE",
                "Only a committable MAPPED result can build an event",
            )
        if (
            provenance is None
            or type(result.staged_writes) is not tuple
            or type(result.unmapped_entries) is not tuple
        ):
            raise _BuildFailure(
                "INVALID_MAPPING_RESULT",
                "Mapping provenance and structured writes are required",
            )
        ref = result.mapping_ref
        if ref is None:
            raise _BuildFailure(
                "MAPPING_REFERENCE_REQUIRED", "The mapping reference is required"
            )
        if not isinstance(ref, MappingReference):
            raise _BuildFailure(
                "INVALID_MAPPING_REFERENCE", "Expected a MappingReference"
            )
        try:
            MappingReference.model_validate(ref.model_dump(warnings=False))
        except ValidationError as error:
            raise _BuildFailure(
                "INVALID_MAPPING_REFERENCE",
                "The reference violates the mapping reference contract",
            ) from error
        prepared = self.index.get_prepared(ref)
        if prepared is None:
            raise _BuildFailure(
                "MAPPING_REFERENCE_MISMATCH",
                "The complete reference is absent from the index",
            )
        try:
            config = prepared.config
        except ValidationError as error:
            raise _BuildFailure(
                "INVALID_PREPARED_MAPPING",
                "The prepared snapshot violates the config contract",
            ) from error
        identity = config.identity
        if (
            (
                identity.mapping_id,
                identity.mapping_version,
                identity.config_format_version,
                identity.schema_version,
                config.target.class_uid,
                (
                    ref.activity_id
                    if isinstance(config.target.activity_id, ActivitySelector)
                    else config.target.activity_id
                ),
                identity.state,
            )
            != (
                ref.mapping_id,
                ref.mapping_version,
                1,
                SCHEMA_VERSION,
                ref.class_uid,
                ref.activity_id,
                prepared.state,
            )
            or ref.config_format_version != 1
            or ref.schema_version != SCHEMA_VERSION
        ):
            raise _BuildFailure(
                "INVALID_PREPARED_MAPPING",
                "The prepared snapshot differs from the reference or contract",
            )

        selector = config.target.activity_id
        if isinstance(selector, ActivitySelector):
            if (
                type(result.activity_token) is not str
                or selector.table.get(result.activity_token) != ref.activity_id
            ):
                raise _BuildFailure(
                    "ACTIVITY_REFERENCE_MISMATCH",
                    "The resolved activity token does not match the mapping reference",
                    "activity_id",
                )
        elif result.activity_token is not None:
            raise _BuildFailure(
                "ACTIVITY_REFERENCE_MISMATCH",
                "Static mapping cannot have a resolved activity token",
                "activity_id",
            )
        checks = SchemaChecks(self.registry, config, activity_id=ref.activity_id)
        if checks.type_uid != ref.type_uid:
            raise _BuildFailure(
                "TYPE_UID_MISMATCH",
                "The reference type UID differs from the registered class and activity",
                "type_uid",
            )
        definition = self.registry.get_class_by_uid(ref.class_uid)
        category = definition.get("category_uid")
        if type(category) is not int or str(category) not in self.registry.get_enum(
            ref.class_uid, "category_uid"
        ):
            raise _BuildFailure(
                "INVALID_CATEGORY_UID",
                "The registry class has no valid category UID",
                "category_uid",
            )

        paths = _write_paths(result, config)
        unmapped = _build_unmapped(result.unmapped_entries, config)
        product = {"name": config.target.product.name}
        if config.target.product.vendor_name is not None:
            product["vendor_name"] = config.target.product.vendor_name
        metadata = {"version": ref.schema_version, "product": product}
        if config.target.profiles:
            metadata["profiles"] = config.target.profiles
        candidate = {
            "class_uid": ref.class_uid,
            "category_uid": category,
            "activity_id": ref.activity_id,
            "type_uid": ref.type_uid,
            "metadata": metadata,
        }

        for path, write in paths:
            leaf = checks.resolve(path, write.target_path)
            expected_arrays = [write.target_path] if leaf["is_array"] else []
            if leaf["array_paths"] != expected_arrays or (
                leaf["is_object"] and not leaf["is_array"]
            ):
                raise _BuildFailure(
                    "INVALID_WRITE_SHAPE",
                    "Expected a scalar leaf or a complete array owner",
                    write.target_path,
                    write.rule_id,
                )
            parent = candidate
            for key in path[:-1]:
                parent = parent.setdefault(key, {})
            parent[path[-1]] = write.value
        if unmapped:
            candidate["unmapped"] = unmapped
        _Structure(checks, config).check_object(candidate, definition["attributes"])
        return deepcopy(candidate)
