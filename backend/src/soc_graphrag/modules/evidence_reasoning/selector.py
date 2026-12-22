import re
from collections.abc import Iterable

from soc_graphrag.modules.query_understanding.models import (
    LiteralSubject,
    Objective,
    QueryResult,
)

from .evaluator import Event
from .models import Assessment, AssessmentStatus, HypothesisId, StageEvidenceRef
from .playbooks import Catalog, Playbook


def select_playbook(
    catalog: Catalog, query: QueryResult
) -> tuple[Playbook, LiteralSubject, Objective] | None:
    candidates = []
    for playbook in catalog.playbooks:
        for objective in query.objectives:
            for subject in objective.subjects:
                if (
                    isinstance(subject, LiteralSubject)
                    and subject.value_type == playbook.subject_type
                ):
                    candidates.append((playbook, subject, objective))
    # A derived task must have one unambiguous subject AND one authority envelope.
    keys = {
        (
            p.id,
            s.value,
            o.constraints.source_id,
            o.constraints.scope,
            o.constraints.start_ms,
            o.constraints.end_ms,
        )
        for p, s, o in candidates
    }
    return candidates[0] if len(keys) == 1 else None


def requested(
    catalog: Catalog, playbook: Playbook, question: str
) -> tuple[HypothesisId, ...]:
    return tuple(
        h.id
        for h in catalog.hypotheses
        if h.playbook == playbook.id
        and any(
            re.search(
                r"(?<!\w)" + re.escape(k.casefold()) + r"(?!\w)", question.casefold()
            )
            for k in h.keywords
        )
    )


def observed(
    catalog: Catalog,
    playbook: Playbook,
    events: Iterable[Event],
    *,
    h03: Assessment | None,
) -> dict[HypothesisId, tuple[StageEvidenceRef, ...]]:
    signals = {}
    if playbook.id == "PB.01":
        ids = catalog.hypothesis("H01").signature_ids
        alerts, paths = [], {}
        for event in events:
            p = event.props
            if p.get("source_event_type") == "alert" and p.get("analytic_uid") in ids:
                alerts.append(event.ref)
            if (
                p.get("source_event_type") == "http_request"
                and p.get("response_code") == 404
                and isinstance(path := p.get("request_path"), str)
                and path
            ):
                paths.setdefault(path, event.ref)
        if alerts:
            signals["H01"] = tuple(alerts)
        if len(paths) >= 2:
            signals["H02"] = tuple(paths.values())[:2]
    else:
        failures = tuple(
            event.ref
            for event in events
            if event.props.get("source_event_type") == "user_auth"
            and event.props.get("status_id") == 2
        )
        if failures:
            signals["H03"] = failures
        if h03 is not None and h03.status is AssessmentStatus.SUPPORTED:
            signals["H04"] = h03.supporting_evidence
    return signals
