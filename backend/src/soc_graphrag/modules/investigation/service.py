from collections.abc import Callable

from pydantic import ValidationError

from soc_graphrag.modules.graph_retrieval import (
    PlanStatus,
    RetrievalBudget,
    RetrievalPlanner,
)
from soc_graphrag.modules.graph_retrieval.executor import EvidenceService
from soc_graphrag.modules.graph_retrieval.service import RetrievalService
from soc_graphrag.modules.graphrag.query_models import (
    Interpretation,
    Mode,
    QueryRequest,
    QueryResult,
    Reason,
    State,
)
from soc_graphrag.modules.graphrag.query_understanding import (
    clarification_for,
    validate_investigation_objectives,
)

from .evaluator import Inventory, evaluate
from .investigation_seed import investigation_seed
from .models import ReasoningResult, RetrievalStage
from .objective_builder import build, plan_supplementary
from .playbooks import (
    AmbiguousPlaybookAnchor,
    Catalog,
    load_catalog,
    select_playbook,
)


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
        self.retrieval = RetrievalService(evidence)
        self.catalog = catalog
        self.catalog_diagnostic = None
        if self.catalog is None:
            try:
                self.catalog = load_catalog()
            except OSError:
                self.catalog_diagnostic = "PLAYBOOK_CATALOG_UNAVAILABLE"
            except (UnicodeError, ValueError, RecursionError, ValidationError):
                self.catalog_diagnostic = "PLAYBOOK_CATALOG_INVALID"
        self.budget = budget if budget is not None else RetrievalBudget()
        if self.budget.max_tool_calls > 100:
            raise ValueError("Investigation allows at most 100 tool calls")

    def _retrieve(self, number, query, budget, diagnostics=()):
        if query is None:
            return RetrievalStage(number=number, diagnostics=diagnostics)
        result, execution = self.retrieval.execute(query, budget=budget)
        if result.status is not PlanStatus.READY:
            return RetrievalStage(
                number=number, diagnostics=(*diagnostics, result.reason)
            )
        return RetrievalStage(
            number=number,
            plan=result.plan,
            execution=execution,
            diagnostics=diagnostics,
        )

    def _recover_seed(self, query: QueryResult, request: QueryRequest) -> QueryResult:
        if (
            self.catalog is None
            or query.status is not State.NEEDS_CLARIFICATION
            or query.reason not in (Reason.SCOPE_REQUIRED, Reason.AMBIGUOUS_REQUEST)
        ):
            return query
        draft = Interpretation(
            status=State.NEEDS_CLARIFICATION,
            objectives=(),
            reason=Reason(query.reason),
        )
        seed = investigation_seed(draft, request, self.catalog)
        if seed is None:
            return query
        try:
            recovered = validate_investigation_objectives(request, seed)
        except ValueError as exc:
            code = getattr(exc, "code", "INVALID_INVESTIGATION_SEED")
            status = getattr(exc, "status", State.INVALID_OUTPUT)
            return query.model_copy(
                update={
                    "status": status,
                    "objectives": (),
                    "execution_order": (),
                    "reason": code,
                    "clarification": clarification_for(code, query.mode),
                }
            )
        return query.model_copy(
            update={
                "status": State.READY,
                "objectives": recovered.objectives,
                "execution_order": recovered.execution_order,
                "reason": None,
                "clarification": None,
            }
        )

    def _retrieval_only(
        self,
        query: QueryResult,
        planner: RetrievalPlanner,
        common: dict,
        diagnostic: str,
        *,
        incomplete: bool = False,
    ) -> ReasoningResult:
        stage = self._retrieve(1, query, planner.budget)
        diagnostics = (diagnostic, *stage.diagnostics)
        if stage.execution is None:
            return ReasoningResult(status="BLOCKED", diagnostics=diagnostics, **common)
        status = stage.execution.status
        if incomplete and status == "COMPLETE":
            status = "PARTIAL"
        return ReasoningResult(
            status=status,
            stages=(stage,),
            diagnostics=diagnostics,
            tool_calls=stage.execution.budget.tool_calls,
            **common,
        )

    def run(self, request: QueryRequest) -> ReasoningResult:
        if request.context.mode is not Mode.INVESTIGATION:
            raise ValueError("Investigation Orchestrator requires Investigation mode")
        query = self._recover_seed(self.understand(request), request)
        common = {
            "query": query,
            "catalog_version": self.catalog.version if self.catalog else "",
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
            diagnostics = (
                (self.catalog_diagnostic, original_plan.reason)
                if self.catalog_diagnostic
                else (original_plan.reason,)
            )
            return ReasoningResult(status="BLOCKED", diagnostics=diagnostics, **common)
        if self.catalog is None:
            return self._retrieval_only(
                query,
                planner,
                common,
                self.catalog_diagnostic or "PLAYBOOK_CATALOG_UNAVAILABLE",
                incomplete=True,
            )
        try:
            selection = select_playbook(self.catalog, query)
        except AmbiguousPlaybookAnchor:
            return self._retrieval_only(
                query,
                planner,
                common,
                "AMBIGUOUS_PLAYBOOK_ANCHOR",
                incomplete=True,
            )
        if selection is None:
            return self._retrieval_only(
                query,
                planner,
                common,
                "NO_UNAMBIGUOUS_PLAYBOOK_SUBJECT",
            )

        playbook, subject, anchor = selection
        common.update(playbook=playbook.id, subject=subject)
        initial, notes = build(
            query, anchor, subject, playbook.survey, planner, include_base=True
        )
        pin = self.evidence.context.copy()
        first = self._retrieve(1, initial, planner.budget, notes)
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
            second = self._retrieve(2, derived, next_planner.budget)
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
