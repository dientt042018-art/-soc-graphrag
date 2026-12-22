from enum import StrEnum
from typing import Literal

from pydantic import Field, model_validator

from soc_graphrag.modules.query_understanding.models import (
    Attempt,
    LiteralSubject,
    Model,
    ObjectiveID,
    QueryResult,
    Text,
)
from soc_graphrag.modules.retrieval_execution.models import (
    EvidenceRef,
    ExecutionResult,
    ExecutionStatus,
    InvestigationEvidenceSet,
)
from soc_graphrag.modules.retrieval_planning import RetrievalPlan

HypothesisId = Literal["H01", "H02", "H03", "H04"]
ActivationReason = Literal["REQUESTED", "OBSERVED"]
FactCode = Literal[
    "APPROVED_ALERT_SIGNATURE",
    "EC01_MATCHING_FLOW",
    "DISTINCT_HTTP_404_PATHS_IN_SCOPED_WINDOW",
    "INDEPENDENT_AUTH_FAILURES_IN_SCOPED_WINDOW",
    "H03_FAILURE_CHAIN",
    "LINKED_LATER_SUCCESS",
]
PlaybookId = Literal["PB.01", "PB.02"]
Task = Literal[
    "alert",
    "alert_flow",
    "http_request",
    "flow",
    "dns",
    "user_auth",
    "ssh_login_accepted",
    "user_acct",
    "user_start",
]


class AssessmentStatus(StrEnum):
    SUPPORTED = "SUPPORTED"
    PARTIALLY_SUPPORTED = "PARTIALLY_SUPPORTED"
    CONTRADICTED = "CONTRADICTED"
    INSUFFICIENT_EVIDENCE = "INSUFFICIENT_EVIDENCE"


class Condition(Model):
    requirement: FactCode
    expected: bool
    observed: bool | None
    met: bool | None

    @model_validator(mode="after")
    def check_comparison(self):
        expected_met = None if self.observed is None else self.observed == self.expected
        if self.met != expected_met:
            raise ValueError("Condition comparison does not match its values")
        return self


class StageEvidenceRef(EvidenceRef):
    stage: Literal[1, 2]


class Fact(Model):
    predicate: FactCode
    expected: bool


class HypothesisDraft(Model):
    statement: Text
    activation_reason: ActivationReason
    basis_evidence: tuple[str, ...]
    facts: tuple[Fact, ...] = Field(min_length=1)


class HypothesisDraftOutput(Model):
    hypotheses: tuple[HypothesisDraft, ...]


class Hypothesis(Model):
    hypothesis_id: Text
    statement: Text
    anchor_objective_id: ObjectiveID
    activation_reason: ActivationReason
    basis_evidence: tuple[StageEvidenceRef, ...]
    facts: tuple[Fact, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def check_observed_basis(self):
        if self.activation_reason == "OBSERVED" and not self.basis_evidence:
            raise ValueError("An observed hypothesis requires evidence")
        return self


class Assessment(Model):
    hypothesis_id: Text
    activation_reason: ActivationReason
    status: AssessmentStatus
    retrieval_coverage: Literal["COMPLETE_FOR_REQUIREMENTS", "LIMITED"]
    conditions: tuple[Condition, ...]
    supporting_evidence: tuple[StageEvidenceRef, ...]
    contradicting_evidence: tuple[StageEvidenceRef, ...] = ()
    missing_evidence: tuple[str, ...]
    limitations: tuple[str, ...]


class RetrievalStage(Model):
    number: Literal[1, 2]
    plan: RetrievalPlan | None = None
    execution: ExecutionResult | None = None
    diagnostics: tuple[str, ...] = ()
    survey_anchor_id: ObjectiveID | None = None
    survey_objective_ids: tuple[ObjectiveID, ...] = ()

    def investigation_objectives(self, anchor_id: ObjectiveID) -> frozenset[str]:
        survey = self.survey_objective_ids if self.survey_anchor_id == anchor_id else ()
        return frozenset((anchor_id, *survey))

    def investigation_view(self, anchor_id: ObjectiveID) -> "RetrievalStage":
        execution = self.execution
        allowed = self.investigation_objectives(anchor_id)
        results = tuple(
            o
            for o in execution.objectives
            if o.objective_id in allowed
            and o.status in (ExecutionStatus.COMPLETE, ExecutionStatus.PARTIAL)
        )
        steps = tuple(s for s in execution.steps if s.objective_id in allowed)
        store = execution.evidence_set
        sections = {}
        for result in results:
            for ref in result.evidence:
                sections.setdefault(ref.kind, {})[ref.key] = getattr(store, ref.kind)[
                    ref.key
                ]
        for key in sections.get("events", {}):
            if key in store.provenance:
                sections.setdefault("provenance", {})[key] = store.provenance[key]
        return self.model_copy(
            update={
                "execution": execution.model_copy(
                    update={
                        "objectives": results,
                        "steps": steps,
                        "evidence_set": InvestigationEvidenceSet.model_validate(
                            sections
                        ),
                    }
                )
            }
        )


class ReasoningResult(Model):
    contract_version: Literal["soc.evidence-reasoning.v1"] = "soc.evidence-reasoning.v1"
    catalog_version: str
    query: QueryResult
    playbook: PlaybookId | None = None
    subject: LiteralSubject | None = None
    hypotheses: tuple[Hypothesis, ...] = ()
    assessments: tuple[Assessment, ...] = ()
    stages: tuple[RetrievalStage, ...] = ()
    status: Literal["COMPLETE", "PARTIAL", "FAILED", "BLOCKED"]
    diagnostics: tuple[str, ...] = ()
    tool_calls: int = 0
    max_tool_calls: int = 100
    additional_llm_calls: Literal[0, 1] = 0
    hypothesis_attempt: Attempt | None = None
    session_snapshot: Literal[False] = False
