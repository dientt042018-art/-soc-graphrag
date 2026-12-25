from collections.abc import Callable
from time import perf_counter

from soc_graphrag.infrastructure.llm import GeminiClient, StructuredClient
from soc_graphrag.modules.graph_retrieval.executor import EvidenceService
from soc_graphrag.modules.graph_retrieval.models import RetrievalBudget
from soc_graphrag.modules.graph_retrieval.service import RetrievalService
from soc_graphrag.modules.graphrag.query_models import (
    Mode,
    QueryRequest,
    State,
    TrustedContext,
)
from soc_graphrag.modules.graphrag.query_understanding import QueryUnderstandingService
from soc_graphrag.modules.investigation import InvestigationOrchestrator
from soc_graphrag.modules.investigation.hypothesis_generation import (
    HypothesisGenerationService,
)
from soc_graphrag.modules.investigation.models import (
    ReasoningResult,
    RetrievalStage,
)
from soc_graphrag.modules.response_generation import ResponseService

from .context import ContextCatalog, ContextError
from .models import GraphRAGRequest, GraphRAGResult, RunMetrics


class GraphRAGService:
    def __init__(
        self,
        catalog: ContextCatalog,
        evidence: Callable[[TrustedContext], EvidenceService],
        client: StructuredClient,
        *,
        provider: str,
        model: str,
        cloud_approved: bool = False,
        max_input_bytes: int = 24_000,
        max_output_bytes: int = 24_000,
    ):
        self.catalog, self.evidence = catalog, evidence
        self.query = QueryUnderstandingService(client)
        self.response = ResponseService(
            client,
            provider=provider,
            model=model,
            max_input_bytes=max_input_bytes,
            max_output_bytes=max_output_bytes,
        )
        self.live = provider == "gemini" or isinstance(client, GeminiClient)
        self.cloud_approved = cloud_approved
        self.client = client
        self.max_input_bytes = max_input_bytes
        self.max_output_bytes = max_output_bytes

    def _run_query(
        self, request: QueryRequest, evidence: EvidenceService, budget: RetrievalBudget
    ) -> ReasoningResult:
        query = self.query.understand(request)
        # Query does not load an investigation catalog. The legacy field stays a string.
        common = {
            "query": query,
            "catalog_version": "",
            "max_tool_calls": budget.max_tool_calls,
        }
        if query.request != request or query.mode is not request.context.mode:
            diagnostics = ("QUERY_CONTEXT_MISMATCH",)
        elif query.status is not State.READY:
            diagnostics = (query.provider_error or query.reason or "QUERY_NOT_READY",)
        else:
            planned, execution = RetrievalService(evidence).execute(
                query, budget=budget
            )
            if execution is not None:
                return ReasoningResult(
                    status=execution.status,
                    stages=(
                        RetrievalStage(
                            number=1, plan=planned.plan, execution=execution
                        ),
                    ),
                    tool_calls=execution.budget.tool_calls,
                    **common,
                )
            diagnostics = (planned.reason,)
        return ReasoningResult(status="BLOCKED", diagnostics=diagnostics, **common)

    def run(self, request: GraphRAGRequest) -> GraphRAGResult:
        started = perf_counter()

        def result(status, *, diagnostic=None, **fields):
            return GraphRAGResult(
                request=request,
                status=status,
                diagnostics=(diagnostic,) if diagnostic else (),
                metrics=RunMetrics(latency_ms=round((perf_counter() - started) * 1000)),
                **fields,
            )

        try:
            context = self.catalog.resolve(request)
        except ContextError as exc:
            return result("CLARIFICATION", diagnostic=str(exc))
        if self.live and not self.cloud_approved:
            return result(
                "BLOCKED", diagnostic="CLOUD_APPROVAL_REQUIRED", context=context
            )
        try:
            evidence = self.evidence(context)
        except ContextError as exc:
            return result("BLOCKED", diagnostic=str(exc), context=context)
        if (evidence.context["target_id"], evidence.context["environment_id"]) != (
            str(context.graph_target_id),
            str(context.environment_id),
        ):
            return result(
                "BLOCKED", diagnostic="TARGET_CONTEXT_MISMATCH", context=context
            )
        query_request = QueryRequest(
            question=request.question, context=context, time=request.time
        )
        if context.mode is Mode.QUERY:
            reasoning = self._run_query(query_request, evidence, request.budget)
        else:
            hypotheses = HypothesisGenerationService(
                self.client,
                cloud_approved=self.cloud_approved or not self.live,
                max_input_bytes=self.max_input_bytes,
            )
            reasoning = InvestigationOrchestrator(
                self.query.understand,
                evidence,
                budget=request.budget,
                generate_hypotheses=hypotheses.generate,
            ).run(query_request)
        response = self.response.generate(
            reasoning.query,
            reasoning.stages,
            reasoning.status,
            hypotheses=reasoning.hypotheses,
            assessments=reasoning.assessments,
        )
        stages = {s.number: s.execution for s in reasoning.stages}
        invalid_citation = False
        for citation in response.citations:
            ref = citation.reference
            stage = stages.get(ref.stage)
            if stage is None or ref.key not in getattr(stage.evidence_set, ref.kind):
                invalid_citation = True
                break
        query = reasoning.query
        generation = response.generation
        interpretation_calls = (
            len(query.attempts)
            if query.provider_error not in ("NOT_CONFIGURED", "INPUT_LIMIT")
            else 0
        )
        hypothesis_attempt = reasoning.hypothesis_attempt
        calls = interpretation_calls + reasoning.additional_llm_calls + generation.calls

        def tokens(field):
            counts = [
                getattr(a, field)
                for a in (*query.attempts, hypothesis_attempt, generation)
                if a is not None and getattr(a, field) is not None
            ]
            return sum(counts) if counts else None

        diagnostics = [*reasoning.diagnostics]
        diagnostics.extend(d for stage in reasoning.stages for d in stage.diagnostics)
        status = reasoning.status
        if invalid_citation:
            status = "FAILED"
            diagnostics.append("UNRESOLVED_RESPONSE_CITATION")
        elif query.status is State.NEEDS_CLARIFICATION:
            status = "CLARIFICATION"
        elif query.provider_error:
            status = "FAILED"
            diagnostics.append(query.provider_error)
        elif response.status == "BLOCKED" and status not in ("FAILED", "BLOCKED"):
            status = "BLOCKED"
            diagnostics.extend(response.limitations)
        if response.fallback_reason:
            diagnostics.append(response.fallback_reason)
        return GraphRAGResult(
            request=request,
            status=status,
            context=context,
            reasoning=reasoning,
            response=None if invalid_citation else response,
            diagnostics=tuple(dict.fromkeys(diagnostics)),
            metrics=RunMetrics(
                latency_ms=round((perf_counter() - started) * 1000),
                llm_calls=calls,
                gemini_calls=calls if self.live else 0,
                retrieval_tool_calls=reasoning.tool_calls,
                interpretation_latency_ms=sum(a.latency_ms for a in query.attempts)
                if query.attempts
                else None,
                response_latency_ms=generation.latency_ms,
                hypothesis_latency_ms=hypothesis_attempt.latency_ms
                if hypothesis_attempt
                else None,
                input_tokens=tokens("input_tokens"),
                output_tokens=tokens("output_tokens"),
                total_tokens=tokens("total_tokens"),
            ),
        )
