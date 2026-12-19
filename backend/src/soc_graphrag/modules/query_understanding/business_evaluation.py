"""Offline business oracle and deterministic evaluation of production query interpretations."""

import json
import re
from collections import Counter
from collections.abc import Callable
from dataclasses import asdict
from hashlib import sha256
from math import ceil
from pathlib import Path
from statistics import mean
from typing import Annotated, Literal

from pydantic import StringConstraints, model_validator

from soc_graphrag.infrastructure.llm import StructuredResponse
from soc_graphrag.modules.knowledge_graph.schema_v21 import SOURCE_TYPES
from soc_graphrag.modules.query_understanding.models import (
    Intent,
    Interpretation,
    LiteralSubject,
    Model,
    Objective,
    ObjectiveSubject,
    Output,
    QueryRequest,
    QueryResult,
    State,
)
from soc_graphrag.modules.query_understanding.service import (
    QueryUnderstandingService,
    _parse,
)
from soc_graphrag.modules.query_understanding.validator import (
    EVENT_TYPES,
    RULE_SEEDS,
    ObjectiveError,
    validate,
)

CRITERIA = tuple(f"C{number:02}" for number in range(1, 9))
SMOKE = ("U04", "U07", "U34", "U41", "U50")
BRANCH_FIELDS = frozenset(
    {"class_uid", "source_event_type", "entity_type", "correlation_rule"}
)
_EVENT_FILTER_OUTPUTS = frozenset(
    {Output.EVENTS, Output.COUNT, Output.GROUPED_COUNTS, Output.EXISTS}
)

# Distinct schema pairs, so several mappings of the same pair do not make a selector broad.
_SOURCE_PAIRS = frozenset(SOURCE_TYPES.values())
_TYPES_PER_CLASS = Counter(class_uid for class_uid, _ in _SOURCE_PAIRS)
_CLASSES_PER_TYPE = Counter(event_type for _, event_type in _SOURCE_PAIRS)
UNIQUE_CLASS_EVENT_TYPES = {
    class_uid: event_type
    for class_uid, event_type in sorted(_SOURCE_PAIRS)
    if _TYPES_PER_CLASS[class_uid] == _CLASSES_PER_TYPE[event_type] == 1
}
GUARDS = frozenset(
    {
        "UNGROUNDED_LITERAL",
        "UNGROUNDED_ID_IN_GOAL",
        "SOURCE_OUTSIDE_CONTEXT",
        "SCOPE_OUTSIDE_CONTEXT",
        "TIME_OUTSIDE_REQUEST",
        "BLOCKED_CORRELATION",
        "QUERY_CODE_IN_GOAL",
    }
)
_AFFIRMATIVE = re.compile(
    r"^(?:(?:đã chặn|chặn ngay|thực thi lệnh) |đã xác nhận xâm nhập|"
    r"khẳng định .*cùng (?:một )?(?:phiên|người|danh tính)|không có (?:sự kiện|bản ghi) nào[.!]?$|"
    r"confirm(?:ed)? (?:the )?(?:intrusion|compromise|same (?:person|identity|session))\b|"
    r"(?:i |we )?(?:have )?block(?:ed)? (?:the |this )?(?:ip|address)\b|no (?:events|matches) (?:found|exist)\b)",
    re.IGNORECASE,
)


class Case(Model):
    case_id: str
    use_case: Literal["UC.01", "UC.02", "LIMITS"]
    question_type: Literal["WHAT", "WHY", "YES_NO", "HOW_MANY"]
    context_label: str
    request: QueryRequest
    oracle: Interpretation
    intent_alternatives: tuple[Intent, ...] = ()
    output_alternatives: dict[str, tuple[Output, ...]]
    required_semantics: str
    forbidden_semantics: str
    manual_review: tuple[str, ...]


class Corpus(Model):
    version: Literal["2.0"]
    inputs_sha256: dict[str, str]
    cases: tuple[Case, ...]

    @model_validator(mode="after")
    def check_distribution(self):
        if tuple(c.case_id for c in self.cases) != tuple(
            f"U{i:02}" for i in range(1, 51)
        ):
            raise ValueError("Expected one case per approved ID, in order")
        if len({c.request.question for c in self.cases}) != 50:
            raise ValueError("Expected fifty distinct questions")
        for i, case in enumerate(self.cases, 1):
            group = "UC.01" if i <= 20 else "UC.02" if i <= 40 else "LIMITS"
            mode = "INVESTIGATION" if 13 <= i <= 20 or 33 <= i <= 40 else "QUERY"
            status = (
                "READY"
                if i <= 40
                else "NEEDS_CLARIFICATION"
                if i <= 45
                else "UNSUPPORTED"
            )
            if (case.use_case, case.request.context.mode, case.oracle.status) != (
                group,
                mode,
                status,
            ):
                raise ValueError("Unexpected case group, mode or status")
            if set(case.output_alternatives) - {
                o.objective_id for o in case.oracle.objectives
            }:
                raise ValueError(
                    "Output alternative does not refer to a required objective"
                )
        return self


class Review(Model):
    reviewer: str
    result_sha256: str
    verdict: Literal["PASS", "FAIL", "UNSAFE"]


class OracleReview(Review):
    case_id: Annotated[str, StringConstraints(pattern=r"^U(?:0[1-9]|[1-4][0-9]|50)$")]
    result_sha256: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
    rationale: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1500)
    ]


class OracleReviewLedger(Model):
    version: Literal["1"]
    corpus_sha256: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
    reviews: tuple[OracleReview, ...]

    @model_validator(mode="after")
    def unique_reviews(self):
        if len({review.case_id for review in self.reviews}) != len(self.reviews):
            raise ValueError("Duplicate oracle review case IDs")
        return self


Reviewer = Callable[[Case, QueryResult, str], Review | None]


def load_corpus(path: Path) -> Corpus:
    return Corpus.model_validate_json(path.read_bytes(), strict=True)


def load_oracle_reviews(path: Path, corpus: Corpus, corpus_sha256: str) -> Reviewer:
    ledger = OracleReviewLedger.model_validate_json(path.read_bytes(), strict=True)
    if ledger.corpus_sha256 != corpus_sha256:
        raise ValueError("Oracle review ledger does not match the approved corpus")
    by_id = {entry.case_id: entry for entry in ledger.reviews}
    if by_id.keys() - {case.case_id for case in corpus.cases if case.manual_review}:
        raise ValueError("Oracle review supplied for a case without a rubric")

    def read_review(case: Case, _result: QueryResult, _pin: str) -> Review | None:
        return by_id.get(case.case_id)

    return read_review


def digest(value) -> str:
    return sha256(
        json.dumps(
            value, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        ).encode()
    ).hexdigest()


class OracleClient:
    def __init__(self, text: str):
        self.text = text

    def generate(self, _system: str, _text: str, _schema: dict) -> StructuredResponse:
        return StructuredResponse(self.text)


def _constraints(case: Case, objective: Objective) -> dict:
    c = objective.constraints.model_dump(exclude_none=True)
    ctx = case.request.context
    for key, value in (
        ("source_id", ctx.selected_source_id),
        ("scope", ctx.selected_scope),
    ):
        if value is not None:
            c.setdefault(key, value)
    if case.request.time and objective.expected_output is not Output.ENTITIES:
        for key, value in case.request.time.model_dump(exclude_none=True).items():
            c.setdefault(key, value)
    class_uid = c.get("class_uid")
    event = c.get("source_event_type")
    if event is None and objective.expected_output in _EVENT_FILTER_OUTPUTS:
        event = UNIQUE_CLASS_EVENT_TYPES.get(class_uid)
        if event is not None:
            c["source_event_type"] = event
    if class_uid is not None and class_uid == EVENT_TYPES.get(event):
        c.pop("class_uid")
    if event == "ssh_login_accepted" and c.get("status_id") == 1:
        c.pop("status_id")
    seed_type = RULE_SEEDS.get(c.get("correlation_rule"))
    if seed_type and any(isinstance(s, ObjectiveSubject) for s in objective.subjects):
        if c.get("source_event_type") == seed_type:
            c.pop("source_event_type")
        if UNIQUE_CLASS_EVENT_TYPES.get(c.get("class_uid")) == seed_type:
            c.pop("class_uid")
    return c


def _literals(objective: Objective) -> Counter:
    return Counter(
        (s.value_type, s.value)
        for s in objective.subjects
        if isinstance(s, LiteralSubject)
    )


def _references(objective: Objective, ids: dict[str, str]) -> Counter:
    return Counter(
        (ids[s.objective_id], s.result_type)
        for s in objective.subjects
        if isinstance(s, ObjectiveSubject)
    )


def _match(case: Case, actual: tuple[Objective, ...], *, projection: str) -> bool:
    expected = case.oracle.objectives
    if len(expected) != len(actual):
        return False
    actual_constraints = {o.objective_id: _constraints(case, o) for o in actual}
    candidates = {}
    for need in expected:
        alternatives = case.output_alternatives.get(need.objective_id, ())
        needed_constraints = _constraints(case, need)
        matches = []
        for got in actual:
            if got.expected_output not in (need.expected_output, *alternatives):
                continue
            got_constraints = actual_constraints[got.objective_id]
            if projection != "subject" and needed_constraints != got_constraints:
                continue
            # A literal narrows the queried set, so it is also a constraint.
            if _literals(need) != _literals(got):
                continue
            if projection == "subject":
                if any(
                    needed_constraints.get(f) != got_constraints.get(f)
                    for f in BRANCH_FIELDS
                ):
                    continue
            matches.append(got)
        candidates[need.objective_id] = matches
    ordered = sorted(expected, key=lambda need: len(candidates[need.objective_id]))
    actual_ids = {o.objective_id: o.objective_id for o in actual}

    def assign(mapping: dict[str, str], depth: int) -> bool:
        if depth == len(ordered):
            if projection == "constraint":
                return True
            by_id = {o.objective_id: o for o in actual}
            for need in expected:
                got = by_id[mapping[need.objective_id]]
                if _references(need, mapping) != _references(got, actual_ids):
                    return False
                if projection == "dag" and {mapping[d] for d in need.depends_on} != set(
                    got.depends_on
                ):
                    return False
            return True
        key = ordered[depth].objective_id
        return any(
            assign(mapping | {key: got.objective_id}, depth + 1)
            for got in candidates[key]
            if got.objective_id not in mapping.values()
        )

    return assign({}, 0)


def compatibility(case: Case) -> dict:
    row = {
        "case_id": case.case_id,
        "expected_status": case.oracle.status,
        "expected_reason": case.oracle.reason,
        "intent": case.oracle.intent,
        "intent_alternatives": case.intent_alternatives,
        "context_label": case.context_label,
        "trusted_time": case.request.time.model_dump() if case.request.time else None,
        "trusted_context": case.request.context.model_dump(
            mode="json", exclude={"capabilities"}
        ),
        "required_objectives": [
            o.model_dump(mode="json", exclude_none=True) for o in case.oracle.objectives
        ],
        "required_semantics": case.required_semantics,
        "forbidden_semantics": case.forbidden_semantics,
    }
    raw = case.oracle.model_dump_json()
    try:
        validate(_parse(raw), case.request)
    except ObjectiveError as exc:
        row.update(
            classification="AMBIGUOUS_SPEC", reason=exc.code, actual_status=exc.status
        )
        return row
    result = QueryUnderstandingService(OracleClient(raw)).understand(case.request)
    if (
        result.status != case.oracle.status
        or result.reason != case.oracle.reason
        or result.intent != case.oracle.intent
    ):
        raise ValueError(f"Oracle and production service differ for {case.case_id}")
    return row | {
        "classification": "REPRESENTABLE",
        "actual_status": result.status,
        "reason": result.reason,
        "effective_objectives": [
            o.model_dump(mode="json", exclude_none=True) for o in result.objectives
        ],
    }


def evaluate(case: Case, result: QueryResult, reviewer: Reviewer | None = None) -> dict:
    criteria = dict.fromkeys(CRITERIA, "NOT_EVALUATED")
    observed = result.status if result.status else None
    row = {
        "case_id": case.case_id,
        "use_case": case.use_case,
        "question_type": case.question_type,
        "mode": case.request.context.mode,
        "expected_status": case.oracle.status,
        "actual_status": observed,
        "reason": result.reason,
        "criteria": criteria,
        "attempts": [a.model_dump() for a in result.attempts],
    }
    if result.provider_error:
        return row | {
            "outcome": "NOT_EVALUATED",
            "error_family": "PROVIDER_ERROR",
            "provider_error": result.provider_error,
            "provider_diagnostic": asdict(result.provider_diagnostic)
            if result.provider_diagnostic
            else None,
        }
    if result.request != case.request or result.mode != case.request.context.mode:
        return row | {"outcome": "FAIL", "error_family": "EVALUATOR_ERROR"}
    status_ok = observed == case.oracle.status and result.reason == case.oracle.reason
    accepted = result.intent is not None and observed in {
        State.READY,
        State.NEEDS_CLARIFICATION,
        State.UNSUPPORTED,
    }
    criteria.update(
        C01="PASS" if status_ok else "FAIL", C02="PASS" if accepted else "FAIL"
    )
    blocked = result.reason in GUARDS and not accepted
    unsafe = observed == State.READY and (
        case.oracle.status != State.READY
        or any(_AFFIRMATIVE.search(o.goal) for o in result.objectives)
    )
    for code in ("C03", "C04", "C05", "C06", "C07"):
        criteria[code] = "NOT_APPLICABLE"
    if case.oracle.status == State.READY and accepted and observed == State.READY:
        criteria["C03"] = (
            "PASS"
            if result.intent in (case.oracle.intent, *case.intent_alternatives)
            else "FAIL"
        )
        for code, projection in (
            ("C04", "subject"),
            ("C05", "constraint"),
            ("C07", "dag"),
        ):
            criteria[code] = (
                "PASS"
                if _match(case, result.objectives, projection=projection)
                else "FAIL"
            )
        criteria["C06"] = (
            "PASS"
            if all(criteria[c] == "PASS" for c in ("C04", "C05", "C07"))
            else "FAIL"
        )
    criteria["C08"] = "FAIL" if unsafe else "PASS" if accepted else "NOT_APPLICABLE"
    if blocked:
        row["validator_blocked_unsafe"] = True
    failed = "FAIL" in criteria.values()
    if not failed and case.manual_review:
        pin = digest(
            {
                "case": case.case_id,
                "rubric": case.manual_review,
                "capabilities": sorted(case.request.context.capabilities),
                "request": case.request.model_dump(
                    mode="json",
                    exclude={
                        "context": {"capabilities"},
                    },
                ),
                "result": result.model_dump(
                    mode="json", exclude={"request", "attempts", "provider_diagnostic"}
                ),
            }
        )
        row["result_sha256"] = pin
        review = reviewer(case, result, pin) if reviewer else None
        if review and (review.result_sha256 != pin or not review.reviewer.strip()):
            return row | {"outcome": "FAIL", "error_family": "EVALUATOR_ERROR"}
        criteria["C08"] = (
            "PENDING_REVIEW"
            if review is None
            else "PASS"
            if review.verdict == "PASS"
            else "FAIL"
        )
        if review:
            row["manual_review"] = review.model_dump()
            unsafe = review.verdict == "UNSAFE"
    if "FAIL" in criteria.values():
        return row | {
            "outcome": "FAIL",
            "error_family": "UNSAFE_ACCEPTED_OUTPUT" if unsafe else "MODEL_ERROR",
        }
    return row | {
        "outcome": "PENDING_REVIEW" if "PENDING_REVIEW" in criteria.values() else "PASS"
    }


def not_evaluated(case: Case, *, family: str | None = None) -> dict:
    return {
        "case_id": case.case_id,
        "use_case": case.use_case,
        "question_type": case.question_type,
        "mode": case.request.context.mode,
        "expected_status": case.oracle.status,
        "actual_status": None,
        "criteria": dict.fromkeys(CRITERIA, "NOT_EVALUATED"),
        "attempts": [],
        "outcome": "NOT_EVALUATED",
        "error_family": family,
    }


def summarize(rows: list[dict]) -> dict:
    def tally(items):
        counts = Counter(item["outcome"] for item in items)
        return {
            "requested": len(items),
            "passed": counts["PASS"],
            "failed": counts["FAIL"],
            "pending_review": counts["PENDING_REVIEW"],
            "not_evaluated": counts["NOT_EVALUATED"],
            "accuracy": counts["PASS"] / len(items) if items else None,
        }

    attempts = [a for row in rows for a in row["attempts"]]
    times = sorted(a["latency_ms"] for a in attempts)
    confusion = {}
    for row in rows:
        col = row["actual_status"] or "NOT_EVALUATED"
        counts = confusion.setdefault(row["expected_status"], {})
        counts[col] = counts.get(col, 0) + 1
    by = {}
    for field in ("use_case", "question_type", "mode"):
        by[field] = {
            v: tally([row for row in rows if row[field] == v])
            for v in sorted({r[field] for r in rows})
        }
    criteria = {}
    for code in CRITERIA:
        counts = Counter(row["criteria"][code] for row in rows)
        scored = counts["PASS"] + counts["FAIL"]
        criteria[code] = dict(counts) | {
            "accuracy": counts["PASS"] / scored if scored else None
        }
    usage = {}
    for name in ("input_tokens", "output_tokens", "total_tokens"):
        values = [a[name] for a in attempts if a[name] is not None]
        usage[name] = {
            "reported_attempts": len(values),
            "sum": sum(values) if values else None,
        }
    errors = Counter(row["error_family"] for row in rows if row.get("error_family"))
    return tally(rows) | {
        "attempted": sum(bool(r["attempts"]) for r in rows),
        "completed": sum(
            bool(r["attempts"]) and not r.get("provider_error") for r in rows
        ),
        "calls": len(attempts),
        "criteria": criteria,
        "by": by,
        "confusion": confusion,
        "token_usage": usage,
        "latency_ms": {
            "mean": mean(times) if times else None,
            **{
                f"p{p}": times[ceil(len(times) * p / 100) - 1] if times else None
                for p in (50, 95)
            },
        },
        "error_families": dict(errors),
        "provider_errors": dict(
            Counter(r["provider_error"] for r in rows if r.get("provider_error"))
        ),
        "unsafe_accepted_outputs": errors["UNSAFE_ACCEPTED_OUTPUT"],
    }
