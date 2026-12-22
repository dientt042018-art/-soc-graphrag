"""Render a bounded local view of verified HTTP events without expanding the cloud payload."""

import re
from collections.abc import Callable

from soc_graphrag.modules.evidence_reasoning.models import (
    ReasoningResult,
    StageEvidenceRef,
)
from soc_graphrag.modules.query_understanding.models import Output
from soc_graphrag.modules.retrieval_execution.models import ExecutionStatus

from .models import HTTPActivity, HTTPActivityList

_METHODS = {
    "GET",
    "HEAD",
    "POST",
    "PUT",
    "PATCH",
    "DELETE",
    "OPTIONS",
    "CONNECT",
    "TRACE",
}
_PATH = re.compile(r"/[A-Za-z0-9._~/-]{0,180}")
_DISPLAY_LIMIT = 20


def _local_path(value):
    if not isinstance(value, str):
        return None
    path = value.partition("?")[0].partition("#")[0]
    if path.startswith("//") or not _PATH.fullmatch(path):
        return None
    if any(len(segment) > 32 or segment == ".." for segment in path.split("/")):
        return None
    return path


def http_activity(
    reasoning: ReasoningResult, cite: Callable[[StageEvidenceRef], str]
) -> HTTPActivityList | None:
    events = {}
    for stage in reasoning.stages:
        execution = stage.execution
        if execution is None:
            continue
        for objective in execution.objectives:
            if objective.output is not Output.EVENTS or objective.status not in (
                ExecutionStatus.COMPLETE,
                ExecutionStatus.PARTIAL,
            ):
                continue
            for ref in objective.evidence:
                if ref.kind != "events" or ref.key in events:
                    continue
                store = execution.evidence_set
                row = store.events[ref.key]["props"]
                if row.get(
                    "source_event_type"
                ) == "http_request" and store.provenance.get(ref.key, {}).get(
                    "raw_references"
                ):
                    events[ref.key] = (
                        StageEvidenceRef(
                            stage=stage.number, kind="events", key=ref.key
                        ),
                        row,
                    )
    if not events:
        return None
    rows = []
    # Preserve the executor's verified order across stages.
    for ref, row in list(events.values())[:_DISPLAY_LIMIT]:
        method, code, time = (
            row.get(k) for k in ("http_method", "response_code", "record_time_ms")
        )
        rows.append(
            HTTPActivity(
                citation=cite(ref),
                method=method
                if isinstance(method, str) and method in _METHODS
                else None,
                status_code=code if type(code) is int and 100 <= code <= 599 else None,
                time_ms=time if type(time) is int else None,
                path=_local_path(row.get("request_path")),
            )
        )
    return HTTPActivityList(observed_events=len(events), rows=tuple(rows))
