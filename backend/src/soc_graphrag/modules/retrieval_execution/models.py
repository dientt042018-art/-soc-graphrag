"""INT.10C results for the INT.10D handoff."""

from enum import StrEnum
from typing import Literal

from pydantic import Field, JsonValue

from soc_graphrag.modules.query_understanding.models import Mode, Model, Output

EvidenceKind = Literal[
    "events",
    "entities",
    "relationships",
    "observations",
    "correlations",
    "aggregations",
    "normalized",
    "provenance",
]
Row = dict[str, JsonValue]


class ExecutionStatus(StrEnum):
    COMPLETE = "COMPLETE"
    PARTIAL = "PARTIAL"
    FAILED = "FAILED"
    BLOCKED = "BLOCKED"
    SKIPPED = "SKIPPED"


class Existence(StrEnum):
    TRUE = "TRUE"
    FALSE = "FALSE"
    UNKNOWN = "UNKNOWN"


class EvidenceRef(Model):
    kind: EvidenceKind
    key: str


class CorrelationSeedResult(Model):
    record_id: str
    rule: str
    status: Literal["MATCHED", "UNMATCHED", "UNCHECKED"]
    complete: bool


class StepResult(Model):
    step_id: str
    objective_id: str
    operation: str
    status: ExecutionStatus
    evidence: tuple[EvidenceRef, ...] = ()
    diagnostics: tuple[str, ...] = ()
    tool_calls: int = 0
    uncovered_seeds: int = 0
    correlation_seeds: tuple[CorrelationSeedResult, ...] = ()
    observation_scope: str | None = None


class ObjectiveResult(Model):
    objective_id: str
    step_id: str
    output: Output
    status: ExecutionStatus
    evidence: tuple[EvidenceRef, ...] = ()
    exists: Existence | None = None
    exact_count: int | None = None


class InvestigationEvidenceSet(Model):
    events: dict[str, Row] = Field(default_factory=dict)
    entities: dict[str, Row] = Field(default_factory=dict)
    relationships: dict[str, Row] = Field(default_factory=dict)
    observations: dict[str, Row] = Field(default_factory=dict)
    correlations: dict[str, Row] = Field(default_factory=dict)
    aggregations: dict[str, Row] = Field(default_factory=dict)
    normalized: dict[str, Row] = Field(default_factory=dict)
    provenance: dict[str, Row] = Field(default_factory=dict)
    session_snapshot: Literal[False] = False
    causal_proof: Literal[False] = False


class BudgetUsage(Model):
    tool_calls: int
    max_tool_calls: int
    llm_calls: Literal[0] = 0


class ExecutionResult(Model):
    contract_version: Literal["soc.retrieval-execution.v1"] = (
        "soc.retrieval-execution.v1"
    )
    status: ExecutionStatus
    mode: Mode
    environment_id: str
    graph_target_id: str
    evidence_set: InvestigationEvidenceSet
    steps: tuple[StepResult, ...] = ()
    objectives: tuple[ObjectiveResult, ...] = ()
    budget: BudgetUsage
    diagnostics: tuple[str, ...] = ()
