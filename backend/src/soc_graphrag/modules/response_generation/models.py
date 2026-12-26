from typing import Literal

from pydantic import Field, JsonValue

from soc_graphrag.modules.graph_retrieval.models import ExecutionStatus, Existence
from soc_graphrag.modules.graphrag.query_models import Mode, Model, Output
from soc_graphrag.modules.investigation.models import (
    Assessment,
    Hypothesis,
    StageEvidenceRef,
)

ANSWER_CHARS = 2400
FINDING_CHARS = 600
MAX_FINDINGS = 8
MAX_CITATIONS = 16
MAX_FINDING_CITATIONS = 12


class ObjectiveCoverage(Model):
    stage: Literal[1, 2]
    objective_id: str
    output: Output
    status: ExecutionStatus
    exact_count: int | None = None
    exists: Existence | None = None
    uncovered_seeds: int = 0
    groups: tuple[dict[str, JsonValue], ...] = ()


class Citation(Model):
    code: str
    reference: StageEvidenceRef


class ObjectivePresentation(Model):
    stage: Literal[1, 2]
    objective_id: str
    retrieved_count: int = Field(ge=0)
    citations: tuple[str, ...] = ()
    criteria: dict[str, JsonValue] = Field(default_factory=dict)
    facts: tuple[dict[str, JsonValue], ...] = ()
    correlation_seeds: tuple[dict[str, JsonValue], ...] = ()


class ResponseContext(Model):
    question: str = Field(repr=False)
    mode: Mode
    payload: dict[str, JsonValue] = Field(repr=False)
    citations: tuple[Citation, ...] = ()
    coverage: tuple[ObjectiveCoverage, ...] = ()
    limitations: tuple[str, ...] = ()
    truncated: bool = False


class Finding(Model):
    text: str = Field(min_length=1, max_length=FINDING_CHARS)
    citations: tuple[str, ...] = Field(max_length=MAX_FINDING_CITATIONS)
    hypothesis: str = Field(default="", max_length=256)


class GeneratedResponse(Model):
    answer: str = Field(min_length=1, max_length=ANSWER_CHARS)
    findings: tuple[Finding, ...] = Field(default=(), max_length=MAX_FINDINGS)


class ValidationDiagnostic(Model):
    stage: Literal["json", "schema", "limits", "citation", "domain"]
    issue: str
    field: str | None = None
    limit: int | None = None
    actual: int | None = None


class HTTPActivity(Model):
    citation: str
    time_ms: int | None = None
    method: str | None = None
    path: str | None = None
    status_code: int | None = None


class HTTPActivityList(Model):
    observed_events: int
    rows: tuple[HTTPActivity, ...]


class GenerationMetadata(Model):
    provider: str
    model: str
    llm_status: Literal["NOT_RUN", "SUCCESS", "PROVIDER_ERROR", "INVALID_OUTPUT"]
    calls: Literal[0, 1] = 0
    latency_ms: int | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    total_tokens: int | None = None
    error: str | None = None
    validation: ValidationDiagnostic | None = None


class ResponseResult(Model):
    contract_version: Literal["soc.response-generation.v2"] = (
        "soc.response-generation.v2"
    )
    mode: Mode
    status: Literal["GENERATED", "FALLBACK", "CLARIFICATION", "BLOCKED"]
    retrieval_status: Literal["COMPLETE", "PARTIAL", "FAILED", "BLOCKED"]
    answer: str
    findings: tuple[Finding, ...] = ()
    citations: tuple[Citation, ...] = ()
    hypotheses: tuple[Hypothesis, ...] = ()
    assessments: tuple[Assessment, ...] = ()
    coverage: tuple[ObjectiveCoverage, ...] = ()
    objective_results: tuple[ObjectivePresentation, ...] = ()
    limitations: tuple[str, ...] = ()
    generation: GenerationMetadata
    fallback_reason: str | None = None
    http_activities: HTTPActivityList | None = None
