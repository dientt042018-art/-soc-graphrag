from typing import Annotated, Literal

from pydantic import Field, StringConstraints

from soc_graphrag.modules.evidence_reasoning.models import ReasoningResult
from soc_graphrag.modules.query_understanding.models import (
    Capability,
    Mode,
    Model,
    TimeWindow,
    TrustedContext,
)
from soc_graphrag.modules.response_generation.models import ResponseResult
from soc_graphrag.modules.retrieval_planning import RetrievalBudget

Selector = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=512)
]


class GraphRAGRequest(Model):
    """Selectors are supplied by the trusted operator, separately from the question."""

    question: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)
    ]
    mode: Mode = Mode.QUERY
    environment: Selector | None = None
    target: Selector | None = None
    allow_all_sources: bool = False
    allowed_sources: tuple[Selector, ...] = Field(default=(), max_length=128)
    source: Selector | None = None
    allowed_scopes: tuple[Selector, ...] = Field(default=(), max_length=128)
    scope: Selector | None = None
    time: TimeWindow | None = None
    capabilities: frozenset[Capability] = frozenset(Capability)
    budget: RetrievalBudget = Field(default_factory=RetrievalBudget)


class RunMetrics(Model):
    latency_ms: int
    llm_calls: int = 0
    gemini_calls: int = 0
    retrieval_tool_calls: int = 0
    input_tokens: int | None = None
    output_tokens: int | None = None
    total_tokens: int | None = None
    interpretation_latency_ms: int | None = None
    response_latency_ms: int | None = None
    hypothesis_latency_ms: int | None = None


class GraphRAGResult(Model):
    contract_version: Literal["soc.graphrag.v1"] = "soc.graphrag.v1"
    request: GraphRAGRequest
    status: Literal["COMPLETE", "PARTIAL", "CLARIFICATION", "BLOCKED", "FAILED"]
    context: TrustedContext | None = None
    reasoning: ReasoningResult | None = None
    response: ResponseResult | None = None
    diagnostics: tuple[str, ...] = ()
    metrics: RunMetrics
