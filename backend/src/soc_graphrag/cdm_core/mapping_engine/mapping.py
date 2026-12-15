"""Execute one classified, prepared mapping and return staged OCSF writes."""

from collections.abc import Mapping
from copy import deepcopy
from dataclasses import dataclass, replace
from zoneinfo import ZoneInfo

from ..schema_registry import SchemaRegistry
from .classification import RuleIndex
from .conditions import CompiledCondition, evaluate_conditions
from .config import SCHEMA_VERSION
from .models import (
    ActivitySelector,
    ArrayRule,
    ClassificationResult,
    ConfigurationError,
    FieldRule,
    MappingConfig,
    MappingInput,
)
from .references import ReferenceStatus, SourceReference, raw_record_uid
from .reporting import (
    MappingExecutionResult,
    MappingIssue,
    MappingProvenance,
    MappingStatus,
    RequiredTarget,
    RuleTrace,
    StagedWrite,
    UnmappedEntry,
    UnmappedTracker,
)
from .schema_checks import SchemaChecks, TargetPath, reserve, target_path
from .transform_catalog import SCALAR_KINDS, TransformOutput, value_kind
from .transform_executor import TransformExecutor
from .transform_runtime_types import (
    InputState,
    TransformContext,
    TransformInput,
    TransformStatus,
)
from .transforms import _integer_decimal_text

_TRANSFORM_FAILURE = {
    TransformStatus.MISSING: MappingStatus.MISSING_DATA,
    TransformStatus.NULL: MappingStatus.MISSING_DATA,
    TransformStatus.INVALID: MappingStatus.INVALID_DATA,
    TransformStatus.CONFLICT: MappingStatus.CONFLICT,
    TransformStatus.TRANSFORM_ERROR: MappingStatus.ERROR,
}
_PRECEDENCE = {
    MappingStatus.MAPPED: 0,
    MappingStatus.MISSING_DATA: 1,
    MappingStatus.INVALID_DATA: 2,
    MappingStatus.CONFLICT: 3,
    MappingStatus.ERROR: 4,
}


def _strongest(statuses):
    return max(statuses, key=_PRECEDENCE.__getitem__, default=MappingStatus.MAPPED)


@dataclass(frozen=True, slots=True)
class _Problem:
    status: MappingStatus
    code: str
    reason: str
    target: str | None = None
    always_block: bool = False


def _schema_problem(error: ConfigurationError, target: str) -> _Problem:
    issue = error.issue
    if issue.code == "WRITER_CONFLICT":
        return _Problem(
            MappingStatus.CONFLICT, issue.code, issue.message, target, always_block=True
        )
    if issue.code in {"TARGET_TYPE", "INVALID_ENUM_VALUE"}:
        return _Problem(MappingStatus.INVALID_DATA, issue.code, issue.message, target)
    return _Problem(
        MappingStatus.ERROR, issue.code, issue.message, target, always_block=True
    )


class _Staging:
    def __init__(self, checks: SchemaChecks, *, item_owner: TargetPath | None = None):
        self.checks = checks
        self.item_owner = item_owner
        self.writers: dict[TargetPath, str] = {}
        self.writes: dict[TargetPath, StagedWrite] = {}
        if item_owner is not None:
            checks.register_array(item_owner)

    def owner_definition(self, text: str, rule_id: str) -> dict:
        path = target_path(text, rule_id)
        leaf = self.checks.resolve(path, rule_id)
        if not leaf["is_array"] or leaf["array_paths"] != [text]:
            raise ConfigurationError(
                "INVALID_ARRAY_TARGET",
                rule_id,
                "Expected a single array dimension at the owner",
            )
        return leaf

    def _check_scalar(self, path: TargetPath, write: StagedWrite) -> None:
        leaf = self.checks.resolve(path, write.rule_id)
        dimensions = [".".join(self.item_owner)] if self.item_owner else []
        if leaf["array_paths"] != dimensions:
            raise ConfigurationError(
                "INVALID_ARRAY_TARGET",
                write.rule_id,
                "Unexpected array dimension in target path",
            )
        if leaf["is_object"]:
            raise ConfigurationError(
                "INVALID_TARGET_SHAPE",
                write.rule_id,
                "Object targets require leaf writers",
            )
        kind = value_kind(write.value)
        self.checks.check_scalar(
            path,
            leaf,
            TransformOutput(frozenset({kind})),
            write.rule_id,
            item_owner=self.item_owner,
        )
        enum = self.checks.registry.get_enum(self.checks.uid, write.target_path)
        if enum:
            key = (
                _integer_decimal_text(write.value)
                if kind == "integer"
                else str(write.value)
            )
            if key not in enum:
                raise ConfigurationError(
                    "INVALID_ENUM_VALUE",
                    write.rule_id,
                    "Value is outside the target enum",
                )

    def stage(
        self, batch: tuple[StagedWrite, ...], *, array: bool = False
    ) -> tuple[_Problem, ...]:
        writers = self.writers.copy()
        pending = {}
        problems = []
        for write in batch:
            try:
                path = target_path(write.target_path, write.rule_id)
                reserve(writers, path, write.rule_id)
            except ConfigurationError as error:
                problems.append(_schema_problem(error, write.target_path))
                continue
            try:
                if array:
                    self.owner_definition(write.target_path, write.rule_id)
                else:
                    self._check_scalar(path, write)
            except ConfigurationError as error:
                problems.append(_schema_problem(error, write.target_path))
            pending[path] = write
        if not problems:
            self.writers = writers
            self.writes.update(pending)
        return tuple(problems)

    def assemble_item(self, definition: dict):
        owner = self.item_owner
        if not self.writes:
            return None, (
                _Problem(
                    MappingStatus.MISSING_DATA,
                    "ARRAY_ITEM_EMPTY",
                    "No item field staged a value",
                ),
            )
        if not definition["is_object"]:
            return self.writes[owner].value, ()

        item = {}
        objects = {owner: item}
        for path, write in self.writes.items():
            node = item
            for depth in range(len(owner), len(path) - 1):
                node = node.setdefault(path[depth], {})
                objects[path[: depth + 1]] = node
            node[path[-1]] = write.value
        problems = []
        for path, node in objects.items():
            leaf = (
                definition
                if path == owner
                else self.checks.resolve(path, ".".join(owner))
            )
            object_type = leaf["object_type"]
            attributes = self.checks.registry.get_object(object_type)["attributes"]
            for name, attr in attributes.items():
                profiles = attr.get("profiles", ())
                active = not profiles or not self.checks.profiles.isdisjoint(profiles)
                if (
                    active
                    and attr["requirement"] == "required"
                    and node.get(name) is None
                ):
                    problems.append(
                        _Problem(
                            MappingStatus.MISSING_DATA,
                            "ARRAY_ITEM_REQUIRED",
                            "A required item attribute is missing or null",
                            ".".join((*path, name)),
                        )
                    )
            constraints = self.checks.registry.get_object_constraints(object_type)
            for kind, names in constraints.items():
                count = sum(
                    _required_state(node, tuple(name.split("."))) == "PRESENT"
                    for name in names
                )
                if count == 0 or (kind == "just_one" and count > 1):
                    status = (
                        MappingStatus.CONFLICT
                        if count > 1
                        else MappingStatus.MISSING_DATA
                    )
                    problems.append(
                        _Problem(
                            status,
                            "ARRAY_ITEM_CONSTRAINT",
                            f"Item violates {kind}",
                            ".".join(path),
                        )
                    )
        return item, tuple(problems)


def _required_state(value, suffix: TargetPath):
    if not suffix:
        return "NULL" if value is None else "PRESENT"
    if isinstance(value, list):
        states = {_required_state(item, suffix) for item in value}
        if not states or "MISSING" in states:
            return "MISSING"
        return "NULL" if "NULL" in states else "PRESENT"
    if isinstance(value, dict) and suffix[0] in value:
        return _required_state(value[suffix[0]], suffix[1:])
    return "MISSING"


@dataclass(frozen=True, slots=True)
class _ArrayItem:
    owner: str
    index: int
    value: object


class MappingRuntime:
    """Reuse the index's preflight policy and execute without reading configuration files."""

    def __init__(
        self,
        index: RuleIndex,
        registry: SchemaRegistry | None = None,
        *,
        executor: TransformExecutor | None = None,
        time_zones: Mapping[str, ZoneInfo] | None = None,
    ):
        self.index = index
        self.registry = SchemaRegistry() if registry is None else registry
        self.executor = TransformExecutor() if executor is None else executor
        self.time_zones = TransformContext(
            time_zones={} if time_zones is None else time_zones
        ).time_zones

    def execute(
        self, event: MappingInput, classification: ClassificationResult
    ) -> MappingExecutionResult:
        run = _Execution(self, event, classification)
        reference = classification.selected_mapping_ref
        if classification.status != "CLASSIFIED" or reference is None:
            run.contract_error(
                "CLASSIFICATION_REQUIRED",
                "Execution requires a classified mapping reference",
            )
            return run.finish()

        prepared = self.index.get_prepared(reference)
        if prepared is None:
            run.contract_error(
                "MAPPING_REFERENCE_MISMATCH",
                "The complete mapping reference is absent from the index",
            )
            return run.finish()
        context = event.source_context
        if (prepared.producer_type, prepared.original_event_type) != (
            context.producer_type,
            context.original_event_type,
        ):
            run.contract_error(
                "MAPPING_SOURCE_MISMATCH",
                "The indexed mapping differs from the input source context",
            )
            return run.finish()

        try:
            config = prepared.config
            identity = config.identity
            if (
                identity.mapping_id,
                identity.mapping_version,
                identity.config_format_version,
                identity.schema_version,
                config.target.class_uid,
                (
                    reference.activity_id
                    if isinstance(config.target.activity_id, ActivitySelector)
                    else config.target.activity_id
                ),
                identity.state,
                config.match.producer_type,
                config.match.original_event_type,
            ) != (
                reference.mapping_id,
                reference.mapping_version,
                reference.config_format_version,
                SCHEMA_VERSION,
                reference.class_uid,
                reference.activity_id,
                prepared.state,
                prepared.producer_type,
                prepared.original_event_type,
            ):
                raise ValueError("Snapshot mismatch")
            if (
                reference.schema_version != SCHEMA_VERSION
                or reference.config_format_version != 1
            ):
                raise ValueError("Schema or format mismatch")
            if prepared.select_reference(event) != reference:
                raise ValueError("Resolved activity reference mismatch")
            checks = SchemaChecks(
                self.registry, config, activity_id=reference.activity_id
            )
            if checks.type_uid != reference.type_uid:
                raise ValueError("Type UID mismatch")
        except ValueError:
            run.contract_error(
                "INVALID_PREPARED_MAPPING",
                "The prepared snapshot violates the runtime contract",
            )
            return run.finish()

        if isinstance(config.target.activity_id, ActivitySelector):
            selector = config.target.activity_id
            run.activity_token = SourceReference.parse(selector.ref).resolve(
                run.record, {}
            ).value
            run.tracker.note(selector.ref, "classify")
        run.execute(config, _Staging(checks))
        return run.finish()


class _Execution:
    def __init__(
        self,
        runtime: MappingRuntime,
        event: MappingInput,
        classification: ClassificationResult,
    ):
        self.runtime = runtime
        self.event = event
        self.reference = classification.selected_mapping_ref
        self.record = event.parsed_record.data
        self.context = event.source_context.model_dump(exclude_unset=True)
        uid = raw_record_uid(
            event.provenance.raw_refs,
            event.source_context.environment_id,
            event.source_context.source_id,
        )
        self.provenance_context = {"record_uid": uid} if uid is not None else {}
        self.tracker = UnmappedTracker(self.record)
        self.trace: list[RuleTrace] = []
        self.issues: list[MappingIssue] = []
        self.blockers: list[MappingStatus] = []
        self.failures: dict[str, MappingStatus] = {}
        self.entries: list[UnmappedEntry] = []
        self.required: list[RequiredTarget] = []
        self.stage: _Staging | None = None
        self.activity_token: str | None = None
        self.singleton_sources: dict[str, str] = {}
        self.tracker.note("context#/producer_type", "classify")
        self.tracker.note("context#/original_event_type", "classify")

    def contract_error(self, code: str, reason: str):
        self.issues.append(MappingIssue(code, "mapping", reason, "error"))
        self.blockers.append(MappingStatus.ERROR)

    def _note(self, ref: str, action: str, item: _ArrayItem | None):
        self.tracker.note(
            ref, action, item.owner if item else None, item.index if item else None
        )
        if (
            item is not None
            and ref.startswith("item#")
            and item.owner in self.singleton_sources
        ):
            self.tracker.note(
                self.singleton_sources[item.owner] + ref.removeprefix("item#"), action
            )

    def _issue(
        self,
        problem: _Problem,
        stage: str,
        rule_id: str,
        *,
        block: bool,
        source_ref: str | None = None,
        item: _ArrayItem | None = None,
        **details,
    ):
        if problem.always_block or (block and item is None):
            self.blockers.append(problem.status)
        self.issues.append(
            MappingIssue(
                problem.code,
                stage,
                problem.reason,
                "error" if block or problem.always_block else "warning",
                rule_id,
                source_ref,
                problem.target,
                item.owner if item else None,
                item.index if item else None,
                **details,
            )
        )

    def _failed_targets(self, targets, status):
        for target in targets:
            self.failures[target] = _strongest(
                (self.failures.get(target, MappingStatus.MAPPED), status)
            )

    def _when(self, specs, rule_id, targets, block, item=None):
        conditions = tuple(
            CompiledCondition.from_spec(spec, allow_item=item is not None)
            for spec in specs
        )
        scope = {} if item is None else {"item": item.value}
        for condition in conditions:
            self._note(condition.reference.text, "read", item)
        matches, issues = evaluate_conditions(
            conditions, self.record, self.context,
            provenance=self.provenance_context, **scope
        )
        refs = tuple(condition.reference.text for condition in conditions)
        for issue in issues:
            self._note(issue.location, "fail", item)
            problem = _Problem(
                MappingStatus.INVALID_DATA, issue.code, issue.message, targets[0]
            )
            self._issue(
                problem,
                "condition",
                rule_id,
                block=block,
                source_ref=issue.location,
                item=item,
            )
        return matches, bool(issues), refs

    def _resolve(self, text, item=None):
        self._note(text, "read", item)
        reference = SourceReference.parse(text, allow_item=item is not None)
        scope = {} if item is None else {"item": item.value}
        return reference.resolve(
            self.record, self.context, provenance=self.provenance_context, **scope
        )

    def _transform(
        self,
        refs,
        transforms,
        rule_id,
        stage,
        target,
        block,
        item=None,
        *,
        allow_null=False,
    ):
        slots = []
        invalid = False
        for pos, ref in enumerate(refs):
            resolved = self._resolve(ref, item)
            slots.append(TransformInput.from_reference(resolved, pos, ref))
            if resolved.status is ReferenceStatus.INVALID_CONTAINER:
                problem = _Problem(
                    MappingStatus.INVALID_DATA,
                    "INVALID_CONTAINER",
                    f"Expected an object before segment {resolved.failed_segment + 1}",
                    target,
                )
                self._issue(
                    problem, stage, rule_id, block=block, source_ref=ref, item=item
                )
                self._note(ref, "fail", item)
                invalid = True
        if invalid:
            return MappingStatus.INVALID_DATA, None, (), (), TransformStatus.INVALID

        source = self.event.source_context
        context = TransformContext(
            producer_type=source.producer_type,
            source_id=source.source_id,
            source_version=source.source_version,
            trusted_time_context=self.context.get("trusted_time_context"),
            mapping_reference=self.reference,
            rule_id=rule_id,
            time_zones=self.runtime.time_zones,
            processing_metadata={
                "processing_run_id": self.event.provenance.processing_run_id,
                "processing_unit_id": self.event.provenance.processing_unit_id,
            },
        )
        result = self.runtime.executor.execute(slots, transforms, context=context)
        if (
            allow_null
            and result.status is TransformStatus.NULL
            and slots[0].state is InputState.NULL
            and (not transforms or all(call.name == "identity" for call in transforms))
        ):
            return MappingStatus.MAPPED, None, result.provenance, refs, result.status
        if result.status is TransformStatus.SUCCESS:
            used = tuple(
                slot.source_ref for slot in slots if slot.state is InputState.VALUE
            )
            if transforms and transforms[0].name == "coalesce":
                used = tuple(
                    trace.source_ref
                    for trace in result.provenance
                    if trace.step == 0 and trace.source_ref
                )
            return (
                MappingStatus.MAPPED,
                result.value,
                result.provenance,
                used,
                result.status,
            )

        status = _TRANSFORM_FAILURE[result.status]
        for issue in result.issues:
            problem = _Problem(
                status, issue.code, issue.message, target, status is MappingStatus.ERROR
            )
            if issue.code in {
                "UNKNOWN_TRANSFORM",
                "INVALID_TRANSFORM_CALL",
                "INVALID_TRANSFORM_ARITY",
                "INVALID_TRANSFORM_PARAMETERS",
                "INVALID_INPUT_SLOT",
            }:
                problem = replace(
                    problem, status=MappingStatus.ERROR, always_block=True
                )
                status = MappingStatus.ERROR
            issue_ref = issue.source_ref or (refs[0] if len(refs) == 1 else None)
            self._issue(
                problem,
                stage,
                rule_id,
                block=block,
                source_ref=issue_ref,
                item=item,
                transform_id=issue.transform_id,
                step=issue.step,
                input_position=issue.input_position,
                exception_type=issue.exception_type,
            )
            for ref in (issue.source_ref,) if issue.source_ref else refs:
                self._note(ref, "fail", item)
        if not result.issues:
            problem = _Problem(
                status,
                result.status.value,
                "The transform did not produce a value",
                target,
                status is MappingStatus.ERROR,
            )
            self._issue(problem, stage, rule_id, block=block, item=item)
            for ref in refs:
                self._note(ref, "fail", item)
        return status, None, result.provenance, (), result.status

    def _stage(self, staging, batch, stage, block, *, item=None, array=False):
        problems = staging.stage(batch, array=array)
        for problem in problems:
            self._issue(problem, stage, batch[0].rule_id, block=block, item=item)
        return _strongest(problem.status for problem in problems)

    def _field(
        self,
        rule: FieldRule,
        staging: _Staging,
        *,
        item: _ArrayItem | None = None,
        primitive=False,
    ):
        owner = ".".join(staging.item_owner) if item else None
        targets = tuple(
            owner if primitive else f"{owner}.{text}" if item else text
            for text in rule.targets()
        )
        block = rule.on_issue == "block"
        matches, invalid, condition_refs = self._when(
            rule.when, rule.id, targets, block, item
        )
        trace_info = (
            {"array_rule_id": item.owner, "item_index": item.index} if item else {}
        )
        if not matches:
            self.trace.append(
                RuleTrace(
                    rule.id,
                    "FAILED" if invalid else "SKIPPED",
                    condition_refs,
                    targets,
                    **trace_info,
                )
            )
            return (
                (MappingStatus.INVALID_DATA if invalid else MappingStatus.MAPPED),
                (),
                targets,
            )

        refs = tuple(rule.inputs)
        status, value, provenance, used, transform_status = self._transform(
            refs,
            rule.transforms,
            rule.id,
            "field",
            targets[0],
            block,
            item,
        )
        if status is MappingStatus.MAPPED:
            batch = tuple(
                StagedWrite(target, value, rule.id, refs, provenance)
                for target in targets
            )
            status = self._stage(staging, batch, "field", block, item=item)
            if status is not MappingStatus.MAPPED:
                for ref in refs:
                    self._note(ref, "fail", item)
        self.trace.append(
            RuleTrace(
                rule.id,
                "STAGED" if status is MappingStatus.MAPPED else "FAILED",
                refs + condition_refs,
                targets,
                transform_status,
                provenance,
                **trace_info,
            )
        )
        return status, used if status is MappingStatus.MAPPED else (), targets

    def _array_item(self, rule, staging, definition, item, source):
        item_failures = []
        optional_failures = []
        consumed = []
        if isinstance(item.value, list):
            value = None
            problems = (
                _Problem(
                    MappingStatus.INVALID_DATA,
                    "NESTED_ARRAY_SOURCE",
                    "Nested source array dimensions are unsupported",
                    rule.to,
                ),
            )
        else:
            primitive = not definition["is_object"]
            for field in rule.fields:
                previous_blockers = len(self.blockers)
                status, used, _ = self._safe_field(
                    field, staging, item=item, primitive=primitive
                )
                if status is not MappingStatus.MAPPED:
                    if (
                        field.on_issue == "block"
                        or len(self.blockers) != previous_blockers
                    ):
                        item_failures.append(status)
                    else:
                        optional_failures.append(status)
                consumed.extend((ref, item) for ref in used)
            value, problems = staging.assemble_item(definition)

        block = rule.on_issue == "block"
        for problem in problems:
            self._issue(
                problem,
                "array",
                rule.id,
                block=block,
                source_ref=source.text,
                item=item,
            )
        if problems:
            item_failures.extend(problem.status for problem in problems)
            item_failures.extend(optional_failures)
        status = _strongest(item_failures)
        if status is not MappingStatus.MAPPED:
            self._note("item#", "fail", item)
            self._issue(
                _Problem(
                    status,
                    "ARRAY_ITEM_FAILED",
                    "The source item could not be staged",
                    rule.to,
                ),
                "array",
                rule.id,
                block=block,
                source_ref=source.text,
                item=item,
            )
        return status, value, consumed

    def _array(self, rule: ArrayRule, staging: _Staging):
        block = rule.on_issue == "block"
        targets = (rule.to,)
        matches, invalid, condition_refs = self._when(
            rule.when, rule.id, targets, block
        )
        if not matches:
            self.trace.append(
                RuleTrace(
                    rule.id, "FAILED" if invalid else "SKIPPED", condition_refs, targets
                )
            )
            if invalid:
                self._failed_targets(targets, MappingStatus.INVALID_DATA)
            return

        source = SourceReference.parse(rule.for_each)
        resolved = self._resolve(source.text)
        source_problem = None
        if resolved.status is ReferenceStatus.MISSING:
            source_problem = _Problem(
                MappingStatus.MISSING_DATA,
                "INPUT_MISSING",
                "Array source is missing",
                rule.to,
            )
        elif resolved.status is ReferenceStatus.INVALID_CONTAINER:
            reason = f"Expected an object before segment {resolved.failed_segment + 1}"
            source_problem = _Problem(
                MappingStatus.INVALID_DATA, "INVALID_CONTAINER", reason, rule.to
            )
        elif resolved.value is None:
            source_problem = _Problem(
                MappingStatus.MISSING_DATA,
                "INPUT_NULL",
                "Array source is null",
                rule.to,
            )
        elif not isinstance(resolved.value, dict if rule.singleton else list):
            source_problem = _Problem(
                MappingStatus.INVALID_DATA,
                "INVALID_ARRAY_SOURCE",
                "Expected a source object" if rule.singleton else "Expected a source array",
                rule.to,
            )

        if source_problem is not None:
            self._issue(
                source_problem, "array", rule.id, block=block, source_ref=source.text
            )
            self._failed_targets(targets, source_problem.status)
            self._note(source.text, "fail", None)
            self.trace.append(
                RuleTrace(rule.id, "FAILED", (source.text, *condition_refs), targets)
            )
            return

        owner = target_path(rule.to, rule.id)
        # Claim in a temporary scope before attempting shape or item validation. A prefix
        # conflict is meaningful even when the new writer's array shape is invalid.
        reserve(staging.writers.copy(), owner, rule.id)
        definition = staging.owner_definition(rule.to, rule.id)
        primitive = not definition["is_object"]
        if rule.singleton and primitive:
            raise ConfigurationError(
                "INVALID_ARRAY_TARGET", rule.id, "singleton requires an object array target"
            )
        if primitive and (len(rule.fields) != 1 or rule.fields[0].to != "."):
            raise ConfigurationError(
                "INVALID_ARRAY_TARGET",
                rule.id,
                "Primitive array requires a single to: '.' field",
            )
        values = []
        consumed = []
        failures = []
        trace_start = len(self.trace)
        source_items = [resolved.value] if rule.singleton else resolved.value
        if rule.singleton and source.namespace == "record":
            self.singleton_sources[rule.id] = source.text
        for index, value in enumerate(source_items):
            item = _ArrayItem(rule.id, index, value)
            self.tracker.inventory_item(
                value, rule.id, index, from_record=source.namespace == "record"
            )
            item_staging = _Staging(staging.checks, item_owner=owner)
            status, item_value, item_consumed = self._array_item(
                rule, item_staging, definition, item, source
            )
            if status is MappingStatus.MAPPED:
                values.append(item_value)
            else:
                failures.append(status)
            consumed.extend(item_consumed)

        item_traces = tuple(self.trace[trace_start:])
        refs = tuple(
            dict.fromkeys(
                (
                    source.text,
                    *(ref for trace in item_traces for ref in trace.source_refs),
                )
            )
        )
        status = _strongest(failures)
        if status is MappingStatus.MAPPED:
            batch = (
                StagedWrite(rule.to, values, rule.id, refs, item_traces=item_traces),
            )
            status = self._stage(staging, batch, "array", block, array=True)
        if status is MappingStatus.MAPPED:
            if not rule.singleton:
                self._note(source.text, "consume", None)
            for ref, item in consumed:
                self._note(ref, "consume", item)
        else:
            self._note(source.text, "fail", None)
            self._failed_targets(targets, status)
            if block:
                self.blockers.append(status)
        self.trace.append(
            RuleTrace(
                rule.id,
                "STAGED" if status is MappingStatus.MAPPED else "FAILED",
                refs + condition_refs,
                targets,
            )
        )

    def _safe_field(self, rule, staging, *, item=None, primitive=False):
        try:
            return self._field(rule, staging, item=item, primitive=primitive)
        except ValueError:
            problem = _Problem(
                MappingStatus.ERROR,
                "INVALID_FIELD_PLAN",
                "Field rule violates the prepared contract",
                always_block=True,
            )
            self._issue(problem, "field", rule.id, block=True, item=item)
            targets = tuple(rule.targets())
            self.trace.append(
                RuleTrace(
                    rule.id,
                    "FAILED",
                    targets=targets,
                    array_rule_id=item.owner if item else None,
                    item_index=item.index if item else None,
                )
            )
            return MappingStatus.ERROR, (), targets

    def _unmapped(self, rules):
        keys = set()
        for rule in rules:
            status = MappingStatus.MAPPED
            provenance = ()
            transform_status = None
            if rule.key in keys:
                status = MappingStatus.CONFLICT
                problem = _Problem(
                    status,
                    "UNMAPPED_KEY_CONFLICT",
                    "Two allowlist entries share a static key",
                    always_block=True,
                )
                self._issue(
                    problem, "unmapped", rule.id, block=True, source_ref=rule.from_ref
                )
            else:
                keys.add(rule.key)
                try:
                    status, value, provenance, _, transform_status = self._transform(
                        (rule.from_ref,),
                        rule.transforms,
                        rule.id,
                        "unmapped",
                        None,
                        False,
                        allow_null=True,
                    )
                except ValueError:
                    status = MappingStatus.ERROR
                    problem = _Problem(
                        status,
                        "INVALID_UNMAPPED_PLAN",
                        "Allowlist rule violates the prepared contract",
                        always_block=True,
                    )
                    self._issue(
                        problem,
                        "unmapped",
                        rule.id,
                        block=True,
                        source_ref=rule.from_ref,
                    )
                if status is MappingStatus.MAPPED and value_kind(
                    value
                ) not in SCALAR_KINDS | {"null"}:
                    status = MappingStatus.INVALID_DATA
                    problem = _Problem(
                        status,
                        "UNMAPPED_TYPE",
                        "An allowlist entry must produce a JSON scalar",
                    )
                    self._issue(
                        problem,
                        "unmapped",
                        rule.id,
                        block=False,
                        source_ref=rule.from_ref,
                    )
                    self._note(rule.from_ref, "fail", None)
                if status is MappingStatus.MAPPED:
                    self.entries.append(
                        UnmappedEntry(
                            rule.key, value, rule.id, rule.from_ref, provenance
                        )
                    )
                    self._note(rule.from_ref, "consume", None)
            self.trace.append(
                RuleTrace(
                    rule.id,
                    "SELECTED" if status is MappingStatus.MAPPED else "FAILED",
                    (rule.from_ref,),
                    transform_status=transform_status,
                    provenance=provenance,
                )
            )

    def _quality(self, targets, staging):
        for target in targets:
            try:
                path = target_path(target, "quality_policy.required_targets")
                staging.checks.resolve(path, "quality_policy.required_targets")
            except ConfigurationError as error:
                self.blockers.append(MappingStatus.ERROR)
                self.required.append(RequiredTarget(target, "MISSING"))
                self.issues.append(
                    MappingIssue(
                        error.issue.code,
                        "quality",
                        error.issue.message,
                        "error",
                        target_path=target,
                    )
                )
                continue
            state = "MISSING"
            for depth in range(len(path), 0, -1):
                if write := staging.writes.get(path[:depth]):
                    state = _required_state(write.value, path[depth:])
                    break
            self.required.append(RequiredTarget(target, state))
            if state != "PRESENT":
                inherited = (
                    self.failures.get(".".join(path[:depth]), MappingStatus.MAPPED)
                    for depth in range(1, len(path) + 1)
                )
                status = _strongest((*inherited, MappingStatus.MISSING_DATA))
                self.blockers.append(status)
                code = (
                    "REQUIRED_TARGET_NULL"
                    if state == "NULL"
                    else "REQUIRED_TARGET_MISSING"
                )
                self.issues.append(
                    MappingIssue(
                        code,
                        "quality",
                        "A required target must be present and non-null",
                        "error",
                        target_path=target,
                    )
                )

    def execute(self, config: MappingConfig, staging: _Staging):
        self.stage = staging
        for rule in config.constants:
            status = self._stage(
                staging, (StagedWrite(rule.to, rule.value, rule.id),), "constant", True
            )
            self.trace.append(
                RuleTrace(
                    rule.id,
                    "STAGED" if status is MappingStatus.MAPPED else "FAILED",
                    targets=(rule.to,),
                )
            )
            if status is not MappingStatus.MAPPED:
                self._failed_targets((rule.to,), status)
        for rule in config.field_rules:
            if not isinstance(rule, FieldRule):
                continue
            status, used, targets = self._safe_field(rule, staging)
            if status is not MappingStatus.MAPPED:
                self._failed_targets(targets, status)
            for ref in used:
                self._note(ref, "consume", None)
        for rule in config.field_rules:
            if not isinstance(rule, ArrayRule):
                continue
            try:
                self._array(rule, staging)
            except ConfigurationError as error:
                problem = _schema_problem(error, rule.to)
                self._issue(
                    problem, "array", rule.id, block=True, source_ref=rule.for_each
                )
                self._failed_targets((rule.to,), problem.status)
                self.trace.append(
                    RuleTrace(rule.id, "FAILED", (rule.for_each,), (rule.to,))
                )
            except ValueError:
                problem = _Problem(
                    MappingStatus.ERROR,
                    "INVALID_ARRAY_PLAN",
                    "Array rule violates the prepared contract",
                    rule.to,
                    always_block=True,
                )
                self._issue(
                    problem, "array", rule.id, block=True, source_ref=rule.for_each
                )
                self.trace.append(
                    RuleTrace(rule.id, "FAILED", (rule.for_each,), (rule.to,))
                )
        self._unmapped(config.unmapped_policy.allow)
        self._quality(config.quality_policy.required_targets, staging)

    def finish(self):
        source = self.event.source_context
        provenance = self.event.provenance
        registry = self.runtime.executor.registry
        revisions = tuple(
            (name, registry.lookup(name).metadata.version) for name in registry.ids
        )
        return MappingExecutionResult(
            self.reference,
            _strongest(self.blockers),
            tuple(self.stage.writes.values()) if self.stage else (),
            self.tracker.results(),
            tuple(self.entries),
            tuple(self.issues),
            tuple(self.trace),
            MappingProvenance(
                provenance.processing_run_id,
                provenance.processing_unit_id,
                tuple(deepcopy(provenance.raw_refs)),
                source.environment_id,
                source.source_id,
                revisions,
            ),
            tuple(self.required),
            activity_token=self.activity_token,
        )
