"""Format verified retrieval evidence for local display."""

from collections.abc import Callable

from soc_graphrag.modules.evidence_reasoning.models import (
    ReasoningResult,
    StageEvidenceRef,
)
from soc_graphrag.modules.query_understanding.models import Output
from soc_graphrag.modules.retrieval_execution.models import ExecutionStatus, Existence

from .context_builder import ContextError
from .http_activity import http_activity
from .models import HTTPActivityList, ObjectiveCoverage, ObjectivePresentation

_MAX_OBJECTIVE_CITATIONS = 20
_PRESENTATION_KINDS = {
    Output.COUNT: {"aggregations"},
    Output.GROUPED_COUNTS: {"aggregations"},
    Output.EXISTS: {"events"},
    Output.EVENTS: {"events"},
    Output.ENTITIES: {"entities"},
    Output.CORRELATIONS: {"correlations"},
    Output.OBSERVATIONS: {"observations"},
    Output.EVIDENCE_DETAILS: {
        "events",
        "entities",
        "relationships",
        "observations",
        "normalized",
        "provenance",
    },
}


def format_results(
    reasoning: ReasoningResult,
    coverage: tuple[ObjectiveCoverage, ...],
    cite: Callable[[StageEvidenceRef], str],
) -> tuple[tuple[ObjectivePresentation, ...], HTTPActivityList | None]:
    stages = {
        s.number: s.execution for s in reasoning.stages if s.execution is not None
    }
    for hypothesis in reasoning.hypotheses:
        for ref in hypothesis.basis_evidence:
            execution = stages.get(ref.stage)
            if execution is None or ref.key not in getattr(
                execution.evidence_set, ref.kind
            ):
                raise ContextError("UNRESOLVED_EVIDENCE")

    http = http_activity(reasoning, cite)
    by_objective = {(row.stage, row.objective_id): row for row in coverage}
    results = []
    for stage, execution in stages.items():
        for objective in execution.objectives:
            official = by_objective[stage, objective.objective_id]
            kinds = _PRESENTATION_KINDS[objective.output]
            if (
                objective.status
                not in (ExecutionStatus.COMPLETE, ExecutionStatus.PARTIAL)
                or objective.output in (Output.COUNT, Output.GROUPED_COUNTS)
                and official.exact_count is None
                or objective.output is Output.EXISTS
                and official.exists is not Existence.TRUE
            ):
                kinds = ()
            keys = tuple(
                dict.fromkeys(ref for ref in objective.evidence if ref.kind in kinds)
            )
            results.append(
                ObjectivePresentation(
                    stage=stage,
                    objective_id=objective.objective_id,
                    retrieved_count=len(keys),
                    citations=tuple(
                        cite(StageEvidenceRef(stage=stage, kind=ref.kind, key=ref.key))
                        for ref in keys[:_MAX_OBJECTIVE_CITATIONS]
                    ),
                )
            )
    return tuple(results), http
