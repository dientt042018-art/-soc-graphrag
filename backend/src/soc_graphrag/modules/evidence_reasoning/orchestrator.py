from collections.abc import Callable

from soc_graphrag.modules.query_understanding.models import (
    Mode,
    QueryRequest,
    QueryResult,
    State,
)
from soc_graphrag.modules.retrieval_execution import RetrievalExecutor
from soc_graphrag.modules.retrieval_execution.executor import EvidenceService
from soc_graphrag.modules.retrieval_planning import (
    PlanStatus,
    RetrievalBudget,
    RetrievalPlanner,
)

from .evaluator import Inventory, evaluate
from .models import ReasoningResult, RetrievalStage
from .objective_builder import build, plan_supplementary
from .playbooks import Catalog, load_catalog
from .selector import select_playbook


def _conflict(first: RetrievalStage, second: RetrievalStage) -> bool:
    if first.execution is None or second.execution is None:
        return False
    a, b = first.execution.evidence_set, second.execution.evidence_set
    for section in (
        "events",
        "entities",
        "relationships",
        "observations",
        "correlations",
        "normalized",
        "provenance",
    ):
        left, right = getattr(a, section), getattr(b, section)
        if any(left[k] != right[k] for k in left.keys() & right.keys()):
            return True
    return False


def _wrong_target(stage, context):
    execution = stage.execution
    return execution is not None and (
        execution.environment_id,
        execution.graph_target_id,
        execution.mode,
    ) != (str(context.environment_id), str(context.graph_target_id), context.mode)


class InvestigationOrchestrator:
    def __init__(
        self,
        understand: Callable[[QueryRequest], QueryResult],
        evidence: EvidenceService,
        *,
        generate_hypotheses: Callable | None = None,
        catalog: Catalog | None = None,
        budget: RetrievalBudget | None = None,
    ):
        self.understand = understand
        self.generate_hypotheses = generate_hypotheses
        self.evidence = evidence
        self.catalog = catalog if catalog is not None else load_catalog()
        self.budget = budget if budget is not None else RetrievalBudget()
        if self.budget.max_tool_calls > 100:
            raise ValueError("Investigation allows at most 100 tool calls")

    def _retrieve(self, number, query, planner, diagnostics=()):
        if query is None:
            return RetrievalStage(number=number, diagnostics=diagnostics)
        result = planner.plan(query)
        if result.status is not PlanStatus.READY:
            return RetrievalStage(
                number=number, diagnostics=(*diagnostics, result.reason)
            )
        execution = RetrievalExecutor(self.evidence, budget=planner.budget).execute(
            result.plan, query
        )
        return RetrievalStage(
            number=number,
            plan=result.plan,
            execution=execution,
            diagnostics=diagnostics,
        )

    def run(self, request: QueryRequest) -> ReasoningResult:
        query = self.understand(request)
        common = {
            "query": query,
            "catalog_version": self.catalog.version,
            "max_tool_calls": self.budget.max_tool_calls,
        }
        if query.request != request or query.mode != request.context.mode:
            return ReasoningResult(
                status="BLOCKED", diagnostics=("QUERY_CONTEXT_MISMATCH",), **common
            )
        if query.status is not State.READY:
            return ReasoningResult(
                status="BLOCKED",
                diagnostics=(
                    query.provider_error or query.reason or "QUERY_NOT_READY",
                ),
                **common,
            )
        planner = RetrievalPlanner(self.budget)
        original_plan = planner.plan(query)
        if original_plan.status is not PlanStatus.READY:
            return ReasoningResult(
                status="BLOCKED", diagnostics=(original_plan.reason,), **common
            )
        selection = (
            select_playbook(self.catalog, query)
            if request.context.mode is Mode.INVESTIGATION
            else None
        )
        if selection is None:
            stage = self._retrieve(1, query, planner)
            diagnostics = (
                ("NO_UNAMBIGUOUS_PLAYBOOK_SUBJECT",)
                if request.context.mode is Mode.INVESTIGATION
                else ()
            )
            return ReasoningResult(
                status=stage.execution.status,
                stages=(stage,),
                diagnostics=diagnostics,
                tool_calls=stage.execution.budget.tool_calls,
                **common,
            )

        playbook, subject, anchor = selection
        common.update(playbook=playbook.id, subject=subject)
        initial, notes = build(
            query, anchor, subject, playbook.survey, planner, include_base=True
        )
        pin = self.evidence.context.copy()
        first = self._retrieve(1, initial, planner, notes)
        original_ids = {o.objective_id for o in query.objectives}
        first = first.model_copy(
            update={
                "survey_anchor_id": anchor.objective_id,
                "survey_objective_ids": tuple(
                    o.objective_id
                    for o in initial.objectives
                    if o.objective_id not in original_ids
                ),
            }
        )
        stages = (first,)
        calls = first.execution.budget.tool_calls if first.execution else 0
        if self.evidence.context != pin or _wrong_target(first, request.context):
            return ReasoningResult(
                status="FAILED",
                stages=stages,
                diagnostics=("CROSS_STAGE_TARGET_CHANGED",),
                tool_calls=calls,
                **common,
            )
        if not first.execution or first.execution.status in ("FAILED", "BLOCKED"):
            return ReasoningResult(
                status=first.execution.status if first.execution else "BLOCKED",
                stages=stages,
                tool_calls=calls,
                **common,
            )
        initial_status = (
            "PARTIAL" if notes or first.execution.status != "COMPLETE" else "COMPLETE"
        )
        initial_result = ReasoningResult(
            status=initial_status,
            stages=stages,
            tool_calls=calls,
            **common,
        )
        if self.generate_hypotheses is None:
            return initial_result.model_copy(
                update={
                    "status": "PARTIAL",
                    "diagnostics": ("HYPOTHESIS_GENERATION_UNAVAILABLE",),
                }
            )

        generated = self.generate_hypotheses(initial_result, anchor, subject)
        common.update(
            hypotheses=generated.hypotheses,
            additional_llm_calls=generated.calls,
            hypothesis_attempt=generated.attempt,
        )
        if generated.status != "GENERATED":
            return ReasoningResult(
                status="PARTIAL",
                stages=stages,
                tool_calls=calls,
                diagnostics=(
                    f"HYPOTHESIS_GENERATION:{generated.diagnostic or generated.status}",
                ),
                **common,
            )
        if not generated.hypotheses:
            return ReasoningResult(
                status=initial_status, stages=stages, tool_calls=calls, **common
            )

        remaining = self.budget.max_tool_calls - calls
        next_planner = RetrievalPlanner(
            self.budget.model_copy(update={"max_tool_calls": max(1, remaining)})
        )
        derived, diagnostics = plan_supplementary(
            query,
            anchor,
            subject,
            generated.hypotheses,
            stages,
            next_planner,
            catalog=self.catalog,
        )
        if derived and remaining <= 0:
            derived = None
            diagnostics += ("REQUEST_TOOL_BUDGET_EXHAUSTED",)
        if derived:
            if self.evidence.context != pin:
                return ReasoningResult(
                    status="FAILED",
                    stages=stages,
                    tool_calls=calls,
                    diagnostics=("CROSS_STAGE_TARGET_CHANGED",),
                    **common,
                )
            second = self._retrieve(2, derived, next_planner)
            stages += (second,)
            calls += second.execution.budget.tool_calls if second.execution else 0
            failure = (
                "CROSS_STAGE_TARGET_CHANGED"
                if self.evidence.context != pin
                or _wrong_target(second, request.context)
                else "CROSS_STAGE_EVIDENCE_CONFLICT"
                if _conflict(first, second)
                else "FOLLOWUP_FAILED"
                if second.execution and second.execution.status == "FAILED"
                else None
            )
            if failure:
                return ReasoningResult(
                    status="FAILED",
                    stages=stages,
                    tool_calls=calls,
                    diagnostics=(failure,),
                    **common,
                )

        inventory = Inventory(
            (first.investigation_view(anchor.objective_id), *stages[1:]),
            subject,
            anchor,
        )
        assessments = evaluate(self.catalog, generated.hypotheses, inventory, subject)
        partial = diagnostics or any(
            s.diagnostics or s.execution is None or s.execution.status != "COMPLETE"
            for s in stages
        )
        return ReasoningResult(
            status="PARTIAL" if partial else "COMPLETE",
            stages=stages,
            assessments=assessments,
            tool_calls=calls,
            diagnostics=diagnostics,
            **common,
        )
