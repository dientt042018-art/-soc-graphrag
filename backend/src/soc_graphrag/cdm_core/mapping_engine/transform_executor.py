"""Execute a validated transform chain without resolving sources or loading data."""

from collections.abc import Sequence
from copy import deepcopy
from dataclasses import replace

from pydantic import ConfigDict, JsonValue, TypeAdapter, ValidationError

from .conditions import same_scalar
from .models import TransformCall
from .transform_catalog import (
    TransformSpecError,
    _allowed_input_types,
    _validate_params,
    value_kind,
)
from .transform_registry import RegisteredTransform, TransformRegistry
from .transform_runtime_types import (
    InputState,
    TransformContext,
    TransformInput,
    TransformIssue,
    TransformProvenance,
    TransformResult,
    TransformStatus,
)

_JSON = TypeAdapter(JsonValue, config=ConfigDict(strict=True, allow_inf_nan=False))
_HANDLES_UNAVAILABLE = {"sum_integers", "coalesce", "sentinel_to_missing"}


def _snapshot_input(slot: TransformInput) -> TransformInput:
    if slot.state is not InputState.VALUE:
        return slot
    try:
        value = _JSON.validate_python(slot.value, strict=True)
    except ValidationError:
        return TransformInput.invalid(slot.position, slot.source_ref)
    return replace(slot, value=value)


def _valid_output(
    entry: RegisteredTransform,
    value,
    slots: tuple[TransformInput, ...],
    call: TransformCall,
) -> bool:
    kind = value_kind(value)
    declared = entry.metadata.output_type
    if declared == "table":
        return any(
            same_scalar(value, member) for member in call.params["table"].values()
        )
    if declared == "same":
        return slots[0].state is InputState.VALUE and kind == value_kind(slots[0].value)
    if declared == "combined":
        return any(
            slot.state is InputState.VALUE and kind == value_kind(slot.value)
            for slot in slots
        )
    return kind == declared


def _execute_step(
    entry: RegisteredTransform,
    slots: tuple[TransformInput, ...],
    call: TransformCall,
    context: TransformContext,
) -> TransformResult:
    spec = entry.metadata
    minimum, maximum = spec.input_arity
    if len(slots) < minimum or (maximum is not None and len(slots) > maximum):
        return TransformResult.failure(
            TransformStatus.INVALID,
            "INVALID_TRANSFORM_ARITY",
            "Input count does not match transform arity",
        )
    try:
        _validate_params(call, spec)
    except TransformSpecError as error:
        return TransformResult.failure(
            TransformStatus.INVALID,
            error.code,
            "Parameters violate the transform catalog",
        )

    for index, slot in enumerate(slots):
        if slot.state is not InputState.VALUE:
            continue
        declared = spec.input_types[min(index, len(spec.input_types) - 1)]
        if value_kind(slot.value) not in _allowed_input_types(call, declared):
            return TransformResult.failure(
                TransformStatus.INVALID,
                "INVALID_TRANSFORM_TYPES",
                "Input type is outside the transform contract",
                slot,
            )
    if call.name not in _HANDLES_UNAVAILABLE:
        for slot in slots:
            if slot.state is not InputState.VALUE:
                return TransformResult.from_unavailable_input(slot)

    result = entry.implementation(slots, deepcopy(call.params), context)
    if (
        not isinstance(result, TransformResult)
        or any(not isinstance(issue, TransformIssue) for issue in result.issues)
        or any(
            not isinstance(trace, TransformProvenance) for trace in result.provenance
        )
    ):
        raise TypeError("Invalid transform result")
    if result.status is TransformStatus.SUCCESS:
        value = _JSON.validate_python(result.value, strict=True)
        if not _valid_output(entry, value, slots, call):
            raise TypeError("Transform output type violates the catalog")
        result = replace(result, value=value)
    return result


class TransformExecutor:
    def __init__(self, registry: TransformRegistry | None = None):
        self.registry = registry if registry is not None else TransformRegistry.p0()

    def execute(
        self,
        inputs: Sequence[TransformInput],
        chain: Sequence[TransformCall] = (),
        *,
        context: TransformContext | None = None,
    ) -> TransformResult:
        context = context if context is not None else TransformContext()
        if any(not isinstance(slot, TransformInput) for slot in inputs):
            return TransformResult.failure(
                TransformStatus.INVALID,
                "INVALID_INPUT_SLOT",
                "Expected a TransformInput",
            )
        slots = tuple(_snapshot_input(slot) for slot in inputs)
        issues = []
        provenance = []
        steps = chain or (TransformCall(name="identity"),)

        for index, call in enumerate(steps):
            if not isinstance(call, TransformCall):
                result = TransformResult.failure(
                    TransformStatus.INVALID,
                    "INVALID_TRANSFORM_CALL",
                    "Expected a TransformCall",
                )
                issues.extend(
                    replace(issue, rule_id=context.rule_id, step=index)
                    for issue in result.issues
                )
                return replace(
                    result, issues=tuple(issues), provenance=tuple(provenance)
                )
            entry = None
            try:
                entry = self.registry.lookup(call.name)
            except KeyError:
                result = TransformResult.failure(
                    TransformStatus.INVALID,
                    "UNKNOWN_TRANSFORM",
                    "Transform is not registered",
                )
            else:
                try:
                    result = _execute_step(entry, slots, call, context)
                except Exception as error:
                    slot = slots[0] if len(slots) == 1 else None
                    result = TransformResult(
                        status=TransformStatus.TRANSFORM_ERROR,
                        issues=(
                            TransformIssue(
                                "TRANSFORM_ERROR",
                                "An unexpected transform error occurred",
                                input_position=slot.position
                                if slot is not None
                                else None,
                                source_ref=slot.source_ref
                                if slot is not None
                                else None,
                                exception_type=type(error).__name__,
                            ),
                        ),
                    )

            origin = (
                TransformProvenance(slots[0].position, slots[0].source_ref)
                if len(slots) == 1
                else TransformProvenance()
            )
            step_traces = result.provenance or (origin,)
            provenance.extend(
                replace(
                    trace,
                    transform_id=call.name,
                    step=index,
                    revision=entry.metadata.version if entry is not None else None,
                )
                for trace in step_traces
            )
            issues.extend(
                replace(
                    issue, transform_id=call.name, step=index, rule_id=context.rule_id
                )
                for issue in result.issues
            )
            if result.status is not TransformStatus.SUCCESS:
                break
            inherited_ref = step_traces[0].source_ref if len(step_traces) == 1 else None
            slots = (TransformInput.from_value(result.value, source_ref=inherited_ref),)
        return replace(result, issues=tuple(issues), provenance=tuple(provenance))
