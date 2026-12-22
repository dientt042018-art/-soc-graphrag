from collections.abc import Callable
from time import perf_counter

from soc_graphrag.infrastructure.llm import GeminiClient, StructuredClient
from soc_graphrag.modules.evidence_reasoning import InvestigationOrchestrator
from soc_graphrag.modules.evidence_reasoning.hypothesis_generation import (
    HypothesisGenerationService,
)
from soc_graphrag.modules.query_understanding.models import (
    QueryRequest,
    State,
    TrustedContext,
)
from soc_graphrag.modules.query_understanding.service import QueryUnderstandingService
from soc_graphrag.modules.response_generation import ResponseService
from soc_graphrag.modules.response_generation.context_builder import (
    _GRAPH_ID,
    _SECRET,
    build_context,
)
from soc_graphrag.modules.retrieval_execution.executor import EvidenceService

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
        self.query = QueryUnderstandingService(client, repair=False)
        self.response = ResponseService(
            client,
            provider=provider,
            model=model,
            max_input_bytes=max_input_bytes,
            max_output_bytes=max_output_bytes,
        )
        self.live = provider == "gemini" or isinstance(client, GeminiClient)
        self.cloud_approved = cloud_approved
        self.hypotheses = HypothesisGenerationService(
            client,
            project=build_context,
            cloud_approved=cloud_approved or not self.live,
            max_input_bytes=max_input_bytes,
            max_output_bytes=max_output_bytes,
        )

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
        if self.live and (
            _SECRET.search(request.question) or _GRAPH_ID.search(request.question)
        ):
            return result("BLOCKED", diagnostic="QUESTION_WITHHELD", context=context)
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
        reasoning = InvestigationOrchestrator(
            self.query.understand,
            evidence,
            budget=request.budget,
            generate_hypotheses=self.hypotheses.generate,
        ).run(
            QueryRequest(question=request.question, context=context, time=request.time)
        )
        response = self.response.generate(reasoning)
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
