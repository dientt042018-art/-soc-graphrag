"""Compile and evaluate the P0 condition set."""

from dataclasses import dataclass

from .models import Condition, Issue, JsonScalar
from .references import ReferenceStatus, SourceReference


def same_scalar(left, right) -> bool:
    return type(left) is type(right) and left == right


@dataclass(frozen=True, slots=True)
class CompiledCondition:
    reference: SourceReference
    op: str
    value: JsonScalar
    values: tuple[JsonScalar, ...]

    @classmethod
    def from_spec(cls, condition: Condition, *, allow_item: bool = False):
        return cls(
            SourceReference.parse(condition.ref, allow_item=allow_item),
            condition.op,
            condition.value,
            tuple(condition.values or ()),
        )

    def matches(self, value) -> bool:
        if self.op == "present":
            return value is not None
        if self.op == "eq":
            return same_scalar(value, self.value)
        return any(same_scalar(value, operand) for operand in self.values)


def evaluate_conditions(
    conditions: tuple[CompiledCondition, ...],
    record: dict,
    context: dict,
    **scope,
) -> tuple[bool, tuple[Issue, ...]]:
    matched = True
    issues = []
    for condition in conditions:
        result = condition.reference.resolve(record, context, **scope)
        if result.status is ReferenceStatus.INVALID_CONTAINER:
            issues.append(
                Issue(
                    code="INVALID_CONTAINER",
                    location=condition.reference.text,
                    message=f"Expected an object before segment {result.failed_segment + 1}",
                )
            )
        if result.status is not ReferenceStatus.FOUND or not condition.matches(
            result.value
        ):
            matched = False
    return matched, tuple(issues)
