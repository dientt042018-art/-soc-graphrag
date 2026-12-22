"""Sanitized explanation of a single business verification case."""

from collections import Counter
from itertools import permutations

from soc_graphrag.modules.knowledge_graph.schema_v21 import RELATIONSHIP_TARGETS
from soc_graphrag.modules.query_understanding.business_evaluation import (
    ACCEPTED_STATES,
    BRANCH_FIELDS,
    UNIQUE_CLASS_EVENT_TYPES,
    Case,
    _constraints,
    _literals,
)
from soc_graphrag.modules.query_understanding.models import (
    Interpretation,
    LiteralSubject,
    Objective,
    ObjectiveSubject,
    QueryResult,
)
from soc_graphrag.modules.query_understanding.validator import (
    EVENT_TYPES,
    RULE_SEEDS,
    STRICT_RULES,
    ObjectiveError,
    _literal,
)

_PUBLIC_CODES = frozenset(EVENT_TYPES) | RULE_SEEDS.keys() | STRICT_RULES
_LITERAL_ERRORS = frozenset(
    {
        "UNGROUNDED_LITERAL",
        "INVALID_EVENT_ID",
        "INVALID_ENTITY_ID",
        "INVALID_IP",
        "INVALID_LITERAL",
        "GRAPH_ID_WRONG_TYPE",
    }
)


class _SafeValues:
    def __init__(self, case: Case):
        self.case = case
        self._aliases = {}

    def _redact(self, value):
        return self._aliases.setdefault(value, f"REDACTED_{len(self._aliases) + 1}")

    def literal(self, kind: str, value: str) -> dict:
        return {
            "value_type": kind,
            "value": value if value in _PUBLIC_CODES else self._redact(value),
            "redacted": value not in _PUBLIC_CODES,
        }

    def constraint(self, field: str, value):
        if value is None:
            return None
        if field in {"scope", "source_id"}:
            selected = getattr(self.case.request.context, f"selected_{field}")
            return "TRUSTED_SELECTION" if value == selected else self._redact(value)
        if field in {"start_ms", "end_ms"}:
            return (
                value
                if value == getattr(self.case.request.time, field, None)
                else self._redact(value)
            )
        if field == "source_event_type" and value not in EVENT_TYPES:
            return self._redact(value)
        if field == "relationship_role" and value not in RELATIONSHIP_TARGETS:
            return self._redact(value)
        if field == "status_id" and value not in {0, 1, 2}:
            return self._redact(value)
        return value


def _aliases(objectives: tuple[Objective, ...], prefix: str) -> dict[str, str]:
    counts = Counter(o.objective_id for o in objectives)
    return {
        o.objective_id: f"{prefix}{i}"
        if counts[o.objective_id] == 1
        else "DUPLICATE_ID"
        for i, o in enumerate(objectives, 1)
    }


def _view(
    objectives: tuple[Objective, ...], prefix: str, safe: _SafeValues
) -> list[dict]:
    aliases = _aliases(objectives, prefix)
    return [
        {
            "objective": f"{prefix}{i}",
            "output": o.expected_output,
            "goal": "WITHHELD",
            "constraints": {
                k: safe.constraint(k, v)
                for k, v in o.constraints.model_dump(exclude_none=True).items()
            },
            "subjects": [
                {"kind": "LITERAL", **safe.literal(s.value_type, s.value)}
                if isinstance(s, LiteralSubject)
                else {
                    "kind": "OBJECTIVE",
                    "target": aliases.get(s.objective_id, "UNKNOWN_ID"),
                    "result_type": s.result_type,
                }
                for s in o.subjects
            ],
            "depends_on": [aliases.get(d, "UNKNOWN_ID") for d in o.depends_on],
        }
        for i, o in enumerate(objectives, 1)
    ]


def _literal_failure(
    case: Case, draft: Interpretation, reason: str | None, safe: _SafeValues
) -> dict | None:
    if reason not in _LITERAL_ERRORS:
        return None
    # The validator checks literal subjects in this order. Reuse the original check
    # to locate the first rejected subject without exposing exception internals.
    for i, objective in enumerate(draft.objectives):
        for j, subject in enumerate(objective.subjects):
            if isinstance(subject, LiteralSubject):
                try:
                    _literal(subject, case.request.question)
                except ObjectiveError as exc:
                    if exc.code != reason:
                        return None
                    return {
                        "code": reason,
                        "path": f"objectives[{i}].subjects[{j}].value",
                        "objective": f"A{i + 1}",
                        **safe.literal(subject.value_type, subject.value),
                    }
    return None


def _normalized_refs(objective: Objective, aliases: dict[str, str]) -> Counter:
    return Counter(
        (aliases.get(s.objective_id, "UNKNOWN_ID"), s.result_type)
        for s in objective.subjects
        if isinstance(s, ObjectiveSubject)
    )


def _normalized_dependencies(objective: Objective, aliases: dict[str, str]) -> set[str]:
    return {
        aliases.get(key, "UNKNOWN_ID")
        for key in (objective.depends_on or objective.referenced_objective_ids)
    }


def _compare(
    case: Case,
    actual: tuple[Objective, ...],
    safe: _SafeValues,
    criteria: dict,
    *,
    validated: bool = True,
) -> dict:
    expected = case.oracle.objectives

    def constraints(objective: Objective) -> dict:
        if validated:
            return _constraints(case, objective)
        return objective.constraints.model_dump(exclude_none=True)

    want = [constraints(o) for o in expected]
    got = [constraints(o) for o in actual]
    size = max(len(expected), len(actual))
    cost = {}
    for e, left in enumerate(expected):
        for a, right in enumerate(actual):
            allowed_outputs = (
                left.expected_output,
                *case.output_alternatives.get(left.objective_id, ()),
            )
            fields = want[e].keys() | got[a].keys()
            changed = {k for k in fields if want[e].get(k) != got[a].get(k)}
            cost[e, a] = (
                1000 * (right.expected_output not in allowed_outputs)
                + 100 * len(changed & BRANCH_FIELDS)
                + len(changed)
                + (_literals(left) != _literals(right))
            )
    # Objective IDs and ordering are independent between oracle and response.
    # Choose the closest one-to-one alignment for explanation only; the evaluator's
    # exact semantic result remains the source of the criterion states.
    aliases = _aliases(actual, "A")

    def references_for(order):
        return {
            expected[e].objective_id: f"A{a + 1}"
            if a < len(actual)
            else f"MISSING_E{e + 1}"
            for e, a in enumerate(order[: len(expected)])
        }

    def score(order):
        mapped = references_for(order)
        dag_cost = 0
        for e, a in enumerate(order[: len(expected)]):
            if a < len(actual):
                left, right = expected[e], actual[a]
                dag_cost += _normalized_refs(left, mapped) != _normalized_refs(
                    right, aliases
                )
                dag_cost += (
                    _normalized_dependencies(left, mapped)
                    != _normalized_dependencies(right, aliases)
                )
        return sum(cost.get((e, a), 0) for e, a in enumerate(order)), dag_cost

    order = min(permutations(range(size)), key=score)
    mapped = references_for(order)
    rows = []
    for e, a in enumerate(order):
        row = {
            "expected": f"E{e + 1}" if e < len(expected) else None,
            "actual": f"A{a + 1}" if a < len(actual) else None,
        }
        if e >= len(expected) or a >= len(actual):
            rows.append(
                row
                | {
                    "difference": "EXTRA_OBJECTIVE"
                    if e >= len(expected)
                    else "MISSING_OBJECTIVE"
                }
            )
            continue
        left, right = expected[e], actual[a]
        fields = want[e].keys() | got[a].keys()
        allowed_outputs = (
            left.expected_output,
            *case.output_alternatives.get(left.objective_id, ()),
        )
        left_refs, right_refs = (
            _normalized_refs(left, mapped),
            _normalized_refs(right, aliases),
        )
        left_deps = _normalized_dependencies(left, mapped)
        right_deps = _normalized_dependencies(right, aliases)
        if validated and want[e].get("source_event_type") == got[a].get(
            "source_event_type"
        ):
            for class_side, type_side in (
                (left.constraints, right.constraints),
                (right.constraints, left.constraints),
            ):
                event_type = UNIQUE_CLASS_EVENT_TYPES.get(class_side.class_uid)
                if (
                    class_side.source_event_type is None
                    and event_type
                    and event_type
                    == type_side.source_event_type
                    == want[e].get("source_event_type")
                ):
                    row["equivalent_event_selector"] = {
                        "class_uid": class_side.class_uid,
                        "source_event_type": event_type,
                    }
        rows.append(
            row
            | {
                "output_matches": right.expected_output in allowed_outputs,
                "constraints": [
                    {
                        "field": k,
                        "expected": safe.constraint(k, want[e].get(k)),
                        "actual": safe.constraint(k, got[a].get(k)),
                    }
                    for k in sorted(fields)
                    if want[e].get(k) != got[a].get(k)
                ],
                "missing_literals": [
                    safe.literal(k, v)
                    for k, v in (_literals(left) - _literals(right)).elements()
                ],
                "extra_literals": [
                    safe.literal(k, v)
                    for k, v in (_literals(right) - _literals(left)).elements()
                ],
                "missing_references": [
                    {"target": ref, "result_type": kind}
                    for ref, kind in (left_refs - right_refs).elements()
                ],
                "extra_references": [
                    {"target": ref, "result_type": kind}
                    for ref, kind in (right_refs - left_refs).elements()
                ],
                "missing_dependencies": sorted(left_deps - right_deps),
                "extra_dependencies": sorted(right_deps - left_deps),
            }
        )
    reasons = {}
    for code in ("C04", "C05", "C06", "C07"):
        if criteria[code] != "FAIL":
            continue
        detail = []
        for i, row in enumerate(rows):
            kinds = [row["difference"]] if "difference" in row else []
            if row.get("output_matches") is False:
                kinds.append("OUTPUT_TYPE_MISMATCH")
            if row.get("missing_literals") or row.get("extra_literals"):
                kinds.append("LITERAL_MISMATCH")
            if row.get("constraints") and (
                code != "C04"
                or any(c["field"] in BRANCH_FIELDS for c in row["constraints"])
            ):
                kinds.append("CONSTRAINT_MISMATCH")
            if code != "C05" and (
                row.get("missing_references") or row.get("extra_references")
            ):
                kinds.append("TYPED_REFERENCE_MISMATCH")
            if code in {"C06", "C07"} and (
                row.get("missing_dependencies") or row.get("extra_dependencies")
            ):
                kinds.append("DEPENDENCY_MISMATCH")
            if kinds:
                detail.append({"comparison_index": i, "causes": kinds})
        reasons[code] = detail or [{"causes": ["NO_EQUIVALENT_ONE_TO_ONE_MATCH"]}]
    return {
        "alignment": "CLOSEST_OBJECTIVES_FOR_EXPLANATION",
        "objectives": rows,
        "criterion_failures": reasons,
    }


def diagnose(
    case: Case, draft: Interpretation | None, result: QueryResult, scored: dict
) -> dict:
    safe = _SafeValues(case)
    accepted = result.status in ACCEPTED_STATES
    report = {
        "format": "soc.query-output-diagnostics.v1",
        "interpretation_before_validation": None,
        "validation": {
            "accepted": accepted,
            "stage": "PROVIDER"
            if result.provider_error
            else "PARSER"
            if draft is None
            else "VALIDATOR",
            "code": result.provider_error or result.reason,
            "literal_failure": None,
        },
        "objectives_after_validation": _view(result.objectives, "A", safe)
        if accepted
        else None,
        "oracle_objectives": _view(case.oracle.objectives, "E", safe),
        "comparison": None,
    }
    if draft is not None:
        report["interpretation_before_validation"] = {
            "status": draft.status,
            "reason": draft.reason,
            "objectives": _view(draft.objectives, "A", safe),
        }
        if not accepted:
            report["validation"]["literal_failure"] = _literal_failure(
                case, draft, result.reason, safe
            )
            if draft.status == case.oracle.status == "READY":
                report["draft_comparison_unscored"] = _compare(
                    case, draft.objectives, safe, scored["criteria"], validated=False
                )
    eligible = accepted and result.status == case.oracle.status == "READY"
    if eligible:
        report["comparison"] = _compare(
            case, result.objectives, safe, scored["criteria"]
        )
    else:
        report["comparison_unavailable"] = (
            "PROVIDER_ERROR"
            if result.provider_error
            else "DRAFT_NOT_PARSED"
            if draft is None
            else "VALIDATOR_REJECTED"
            if not accepted
            else "NO_ACCEPTED_READY_PAIR"
        )
    return report
