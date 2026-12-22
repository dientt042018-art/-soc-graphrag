from collections import defaultdict
from ipaddress import ip_address
from itertools import chain
from typing import NamedTuple

from soc_graphrag.modules.query_understanding.models import (
    LiteralSubject,
    Objective,
    Output,
)
from soc_graphrag.modules.retrieval_execution.models import ExecutionStatus
from soc_graphrag.modules.retrieval_planning.models import FindEventsParameters

from .models import (
    Assessment,
    AssessmentStatus,
    Condition,
    FactCode,
    Hypothesis,
    RetrievalStage,
    StageEvidenceRef,
)
from .playbooks import FACT_CATALOG, Catalog


class Event(NamedTuple):
    ref: StageEvidenceRef
    props: dict
    raw: frozenset[str]


def _subject(props: dict, subject: LiteralSubject) -> bool:
    if subject.value_type == "USERNAME":
        return props.get("account_label") == subject.value
    return subject.value in props.get("observed_ips", ())


def _timestamp(props: dict) -> int | None:
    value = props.get("record_time_ms")
    return (
        value
        if props.get("time_kind") == "activity_reported" and type(value) is int
        else None
    )


class Inventory:
    def __init__(
        self,
        stages: tuple[RetrievalStage, ...],
        subject: LiteralSubject,
        anchor: Objective,
    ):
        self.events = {}
        self.correlations = []
        self.checked_alerts = set()
        self.complete = set()
        c = anchor.constraints
        for stage in stages:
            result = stage.execution
            if (
                result is None
                or stage.plan is None
                or result.status is ExecutionStatus.FAILED
            ):
                continue
            store = result.evidence_set
            for rid, row in store.events.items():
                props = row["props"]
                pin = store.provenance.get(rid)
                if not pin or not pin["raw_references"] or not _subject(props, subject):
                    continue
                if (
                    c.source_id
                    and props.get("source_id") != str(c.source_id)
                    or c.scope
                    and c.scope
                    not in (
                        props.get("host_scope"),
                        props.get("sensor_scope"),
                        props.get("account_observation_scope"),
                    )
                ):
                    continue
                t = _timestamp(props)
                if (
                    c.start_ms is not None
                    and (t is None or t < c.start_ms)
                    or c.end_ms is not None
                    and (t is None or t > c.end_ms)
                ):
                    continue
                self.events.setdefault(
                    rid,
                    Event(
                        StageEvidenceRef(kind="events", key=rid, stage=stage.number),
                        props,
                        frozenset(
                            ref["raw_record_id"] for ref in pin["raw_references"]
                        ),
                    ),
                )
            for key, row in store.correlations.items():
                if (
                    row.get("matched_record_id") in store.events
                    and row.get("matched_record_id") in store.provenance
                ):
                    self.correlations.append(
                        (
                            StageEvidenceRef(
                                kind="correlations", key=key, stage=stage.number
                            ),
                            row,
                        )
                    )
            specs = {step.step_id: step for step in stage.plan.steps}
            for step in result.steps:
                planned = specs[step.step_id]
                p = planned.parameters
                self.checked_alerts.update(
                    seed.record_id
                    for seed in step.correlation_seeds
                    if seed.rule == "EC.01" and seed.complete
                )
                if (
                    step.status is not ExecutionStatus.COMPLETE
                    or planned.output is not Output.EVENTS
                    or not isinstance(p, FindEventsParameters)
                ):
                    continue
                f = p.filters
                context = stage.plan.context
                sources = (
                    (str(c.source_id),)
                    if c.source_id
                    else (
                        ()
                        if context.allow_all_sources
                        else tuple(map(str, context.allowed_source_ids))
                    )
                )
                scopes = (c.scope,) if c.scope else context.allowed_scopes
                if (
                    set(f.source_ids or ((f.source_id,) if f.source_id else ()))
                    == set(sources)
                    and set(f.scopes or ((f.scope,) if f.scope else ())) == set(scopes)
                    and (f.start_ms, f.end_ms) == (c.start_ms, c.end_ms)
                    and f.class_uid is None
                    and f.status_id is None
                    and all(
                        ref.kind != "events" or ref.key in self.events
                        for ref in step.evidence
                    )
                    and (f.observed_ip, f.observed_account)
                    == (
                        (subject.value, None)
                        if subject.value_type == "IP"
                        else (None, subject.value)
                    )
                ):
                    self.complete.add(f.source_event_type)

    def rows(self, event_type):
        return tuple(
            e
            for e in self.events.values()
            if e.props.get("source_event_type") == event_type
        )


def _window(rows, threshold: int, window: int, *, distinct_path: bool = False):
    """Return minimal qualifying windows without counting reused raw evidence."""
    ordered = sorted(rows, key=lambda e: (_timestamp(e.props), e.ref.key))
    for start, seed in enumerate(ordered):
        selected, seen, raw = [], set(), set()
        begin = _timestamp(seed.props)
        for event in ordered[start:]:
            if _timestamp(event.props) - begin > window:
                break
            identity = (
                event.props["request_path"]
                if distinct_path
                else event.props.get("audit_serial") or event.ref.key
            )
            if raw.isdisjoint(event.raw) and identity not in seen:
                selected.append(event)
                seen.add(identity)
                raw.update(event.raw)
                if len(selected) == threshold:
                    yield tuple(selected)
                    break


def _auth_key(event: Event):
    p = event.props
    return tuple(
        p.get(k)
        for k in (
            "environment_id",
            "account_label",
            "account_observation_scope",
            "host_scope",
            "source_id",
            "service_name",
        )
    )


def _authentication(inv: Inventory, threshold: int, window: int):
    candidates = [e for e in inv.rows("user_auth") if e.props.get("status_id") == 2]
    groups = defaultdict(list)
    incomplete = any(
        e.props.get("status_id") not in (1, 2) for e in inv.rows("user_auth")
    )
    for event in candidates:
        key = _auth_key(event)
        if (
            not all(key)
            or _timestamp(event.props) is None
            or event.props.get("scope_status") != "VERIFIED_REPLAY_SCOPE"
        ):
            incomplete = True
        else:
            groups[key].append(event)
    windows = (
        window_
        for group in groups.values()
        for window_ in _window(group, threshold, window)
    )
    return candidates, windows, incomplete


# A verified predicate value, its retrieval coverage, and the positive witness.
type Check = tuple[bool | None, bool, tuple[StageEvidenceRef, ...]]


def _check(witness, complete) -> Check:
    refs = tuple(witness)
    return (True if refs else False if complete else None, complete, refs)


def _alerts(catalog, inv):
    signatures = catalog.hypothesis("H01").signature_ids
    alerts = inv.rows("alert")
    candidates = {
        event.ref.key: event.ref
        for event in alerts
        if event.props.get("analytic_uid") in signatures
    }
    pair = next(
        (
            (candidates[c["seed_record_id"]], ref)
            for ref, c in inv.correlations
            if c.get("seed_record_id") in candidates
            and c.get("rule") == "EC.01"
            and c.get("outcome") == "IDENTIFIER_MATCH_MS"
            and c.get("physical_edge") is False
        ),
        (),
    )
    coverage = "alert" in inv.complete and all(
        e.props.get("analytic_uid") for e in alerts
    )
    return {
        "APPROVED_ALERT_SIGNATURE": _check(
            pair[:1] or tuple(candidates.values())[:1], coverage
        ),
        "EC01_MATCHING_FLOW": _check(
            pair, coverage and candidates.keys() <= inv.checked_alerts
        ),
    }


def _http(catalog, inv, subject):
    policy = catalog.hypothesis("H02")
    groups = defaultdict(list)
    incomplete = False
    for event in inv.rows("http_request"):
        p = event.props
        if type(p.get("response_code")) is not int:
            incomplete = True
        if p.get("response_code") != 404:
            continue
        try:
            source = ip_address(p.get("src_ip"))
        except ValueError:
            incomplete = True
            continue
        if source != ip_address(subject.value):
            continue
        if (
            not all(
                p.get(k)
                for k in ("environment_id", "host_scope", "source_id", "request_path")
            )
            or p.get("scope_status") != "VERIFIED_REPLAY_SCOPE"
            or _timestamp(p) is None
        ):
            incomplete = True
            continue
        groups[(p["environment_id"], p["source_id"], p["host_scope"], source)].append(
            event
        )
    match = next(
        (
            w
            for group in groups.values()
            for w in _window(
                group, policy.minimum, policy.window_seconds * 1000, distinct_path=True
            )
        ),
        (),
    )
    return _check(
        (e.ref for e in match) if match else (),
        "http_request" in inv.complete and not incomplete,
    )


def _auth_facts(catalog, inv, *, linked_required):
    policy = catalog.hypothesis("H03")
    _, windows, incomplete = _authentication(
        inv, policy.minimum, policy.window_seconds * 1000
    )
    complete = "user_auth" in inv.complete and not incomplete
    first = next(windows, ())
    linked, linked_complete = (), False
    if linked_required:
        link_window = catalog.hypothesis("H04").window_seconds * 1000
        ssh = inv.rows("ssh_login_accepted")
        successes = [
            e for e in (*inv.rows("user_auth"), *ssh) if e.props.get("status_id") == 1
        ]
        linked_complete = (
            complete
            and "ssh_login_accepted" in inv.complete
            and all(e.props.get("status_id") in (1, 2) for e in ssh)
            and all(
                all(_auth_key(e))
                and _timestamp(e.props) is not None
                and e.props.get("scope_status") == "VERIFIED_REPLAY_SCOPE"
                for e in successes
            )
        )
        for window in chain((first,), windows) if first else ():
            key = _auth_key(window[-1])
            last = _timestamp(window[-1].props)
            raw = set().union(*(e.raw for e in window))
            success = next(
                (
                    e
                    for e in successes
                    if _auth_key(e) == key
                    and e.props.get("scope_status") == "VERIFIED_REPLAY_SCOPE"
                    and (time := _timestamp(e.props)) is not None
                    and 0 < time - last <= link_window
                    and raw.isdisjoint(e.raw)
                ),
                None,
            )
            if success:
                first, linked = window, (*window, success)
                break
    failures = _check(tuple(e.ref for e in first), complete)
    return {
        "INDEPENDENT_AUTH_FAILURES_IN_SCOPED_WINDOW": failures,
        "H03_FAILURE_CHAIN": failures,
        "LINKED_LATER_SUCCESS": _check(tuple(e.ref for e in linked), linked_complete),
    }


def evaluate(
    catalog: Catalog,
    hypotheses: tuple[Hypothesis, ...],
    inv: Inventory,
    subject: LiteralSubject,
) -> tuple[Assessment, ...]:
    """Evaluate each predicate once against the same investigation inventory."""
    required = {
        fact.predicate
        for h in hypotheses
        for fact in h.facts
        if subject.value_type in FACT_CATALOG[fact.predicate][1]
    }
    checks: dict[FactCode, Check] = {}
    if required & {"APPROVED_ALERT_SIGNATURE", "EC01_MATCHING_FLOW"}:
        checks.update(_alerts(catalog, inv))
    if "DISTINCT_HTTP_404_PATHS_IN_SCOPED_WINDOW" in required:
        checks["DISTINCT_HTTP_404_PATHS_IN_SCOPED_WINDOW"] = _http(
            catalog, inv, subject
        )
    if required & {
        "INDEPENDENT_AUTH_FAILURES_IN_SCOPED_WINDOW",
        "H03_FAILURE_CHAIN",
        "LINKED_LATER_SUCCESS",
    }:
        checks.update(
            _auth_facts(
                catalog, inv, linked_required="LINKED_LATER_SUCCESS" in required
            )
        )

    assessments = []
    for h in hypotheses:
        conditions, supporting, contradicting, missing = [], [], [], []
        complete = True
        for fact in h.facts:
            observed, covered, refs = checks.get(fact.predicate, (None, False, ()))
            met = None if observed is None else observed == fact.expected
            conditions.append(
                Condition(
                    requirement=fact.predicate,
                    expected=fact.expected,
                    observed=observed,
                    met=met,
                )
            )
            complete &= covered
            if met is None:
                missing.append(fact.predicate)
            elif met:
                supporting.extend(refs)
            else:
                contradicting.extend(refs)
        outcomes = {c.met for c in conditions}
        if False in outcomes:
            status = AssessmentStatus.CONTRADICTED
        elif outcomes == {True}:
            status = AssessmentStatus.SUPPORTED
        elif True in outcomes:
            status = AssessmentStatus.PARTIALLY_SUPPORTED
        else:
            status = AssessmentStatus.INSUFFICIENT_EVIDENCE
        assessments.append(
            Assessment(
                hypothesis_id=h.hypothesis_id,
                activation_reason=h.activation_reason,
                status=status,
                conditions=tuple(conditions),
                supporting_evidence=tuple(dict.fromkeys(supporting)),
                contradicting_evidence=tuple(dict.fromkeys(contradicting)),
                missing_evidence=tuple(missing),
                retrieval_coverage="COMPLETE_FOR_REQUIREMENTS"
                if complete
                else "LIMITED",
                limitations=tuple(
                    dict.fromkeys(
                        note
                        for fact in h.facts
                        for note in FACT_CATALOG[fact.predicate][2]
                    )
                ),
            )
        )
    return tuple(assessments)
