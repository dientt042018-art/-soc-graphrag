"""Run a validated query through the existing retrieval pipeline."""

from soc_graphrag.modules.graphrag.query_models import QueryResult

from .executor import EvidenceService, RetrievalExecutor
from .models import ExecutionResult, PlanResult, RetrievalBudget
from .planner import RetrievalPlanner


class RetrievalService:
    def __init__(self, evidence: EvidenceService):
        self._evidence = evidence

    def execute(
        self, query: QueryResult, *, budget: RetrievalBudget
    ) -> tuple[PlanResult, ExecutionResult | None]:
        """Retain planning diagnostics and the plan needed by stage readback."""
        planned = RetrievalPlanner(budget).plan(query)
        if planned.plan is None:
            return planned, None
        execution = RetrievalExecutor(self._evidence, budget=budget).execute(
            planned.plan, query
        )
        return planned, execution
