"""Generate hypotheses from approved, projected evidence in a single provider call."""

import json
from collections.abc import Callable
from dataclasses import asdict, dataclass
from time import perf_counter
from typing import Literal

from soc_graphrag.core.llm_config import LLMSettings
from soc_graphrag.infrastructure.llm import (
    ErrorCode,
    GeminiClient,
    LLMError,
    StructuredClient,
)
from soc_graphrag.modules.query_understanding.models import (
    Attempt,
    LiteralSubject,
    Mode,
    Objective,
    State,
)
from soc_graphrag.modules.query_understanding.service import (
    _invalid_constant,
    _strict_object,
)

from .hypothesis_prompts import SYSTEM_PROMPT, HypothesisContextError, build_request
from .models import Hypothesis, HypothesisDraftOutput, ReasoningResult


@dataclass(frozen=True, slots=True)
class HypothesisGenerationResult:
    status: Literal["GENERATED", "BLOCKED", "PROVIDER_ERROR", "INVALID_OUTPUT"]
    hypotheses: tuple[Hypothesis, ...] = ()
    calls: Literal[0, 1] = 0
    attempt: Attempt | None = None
    diagnostic: str | None = None


class HypothesisGenerationService:
    def __init__(
        self,
        client: StructuredClient,
        *,
        project: Callable,
        cloud_approved: bool = False,
        max_input_bytes: int = 24_000,
        max_output_bytes: int = 24_000,
    ):
        self.client, self.project = client, project
        self.cloud_approved = cloud_approved
        self.max_input_bytes, self.max_output_bytes = max_input_bytes, max_output_bytes

    @classmethod
    def from_settings(
        cls, settings: LLMSettings, *, project: Callable, cloud_approved: bool = False
    ):
        return cls(
            GeminiClient(settings),
            project=project,
            cloud_approved=cloud_approved,
            max_input_bytes=settings.llm_input_bytes,
            max_output_bytes=settings.llm_output_bytes,
        )

    def generate(
        self,
        reasoning: ReasoningResult,
        objective: Objective,
        subject: LiteralSubject,
        *,
        explicitly_requested: bool = False,
    ) -> HypothesisGenerationResult:
        def blocked(code):
            return HypothesisGenerationResult("BLOCKED", diagnostic=code)

        query = reasoning.query
        if (
            query.mode is not Mode.INVESTIGATION
            or query.request.context.mode is not Mode.INVESTIGATION
        ):
            return blocked("INVESTIGATION_REQUIRED")
        if not self.cloud_approved:
            return blocked("CLOUD_APPROVAL_REQUIRED")
        if (
            query.status is not State.READY
            or reasoning.status not in ("COMPLETE", "PARTIAL")
            or objective not in query.objectives
            or subject not in objective.subjects
            or subject.value_type not in ("IP", "USERNAME")
            or (reasoning.subject is not None and reasoning.subject != subject)
            or any(other != subject for other in objective.subjects)
        ):
            return blocked("INVALID_ANCHOR")
        try:
            text, schema, aliases, predicates = build_request(
                reasoning,
                objective,
                subject,
                project=self.project,
                explicitly_requested=explicitly_requested,
                max_input_bytes=self.max_input_bytes,
            )
        except HypothesisContextError as exc:
            return blocked(str(exc))
        except (OSError, UnicodeError, json.JSONDecodeError):
            return blocked("SEMANTIC_CATALOG_UNAVAILABLE")

        started = perf_counter()
        try:
            response = self.client.generate(SYSTEM_PROMPT, text, schema)
        except LLMError as exc:
            elapsed = round((perf_counter() - started) * 1000)
            invalid = exc.code is ErrorCode.OUTPUT_LIMIT
            return HypothesisGenerationResult(
                "INVALID_OUTPUT" if invalid else "PROVIDER_ERROR",
                calls=0
                if exc.code in (ErrorCode.INPUT_LIMIT, ErrorCode.NOT_CONFIGURED)
                else 1,
                attempt=Attempt(latency_ms=elapsed, **asdict(exc.usage)),
                diagnostic=exc.code.value,
            )

        elapsed = round((perf_counter() - started) * 1000)
        attempt = Attempt(latency_ms=elapsed, **asdict(response.usage))

        def invalid_output(code):
            return HypothesisGenerationResult(
                "INVALID_OUTPUT",
                calls=1,
                attempt=attempt,
                diagnostic=code,
            )

        try:
            if len(response.text.encode("utf-8")) > self.max_output_bytes:
                return invalid_output("OUTPUT_LIMIT")
            # Check JSON object keys before strict JSON-mode model validation.
            json.loads(
                response.text,
                object_pairs_hook=_strict_object,
                parse_constant=_invalid_constant,
            )
            output = HypothesisDraftOutput.model_validate_json(
                response.text, strict=True
            )
        except (ValueError, RecursionError):
            return invalid_output("INVALID_STRUCTURE")

        hypotheses = []
        for index, draft in enumerate(output.hypotheses, 1):
            if any(alias not in aliases for alias in draft.basis_evidence):
                return invalid_output("UNKNOWN_BASIS")
            if draft.activation_reason == "OBSERVED" and not draft.basis_evidence:
                return invalid_output("MISSING_OBSERVED_BASIS")
            if draft.activation_reason == "REQUESTED" and not explicitly_requested:
                return invalid_output("UNVERIFIED_REQUESTED_BASIS")
            expected = {}
            for fact in draft.facts:
                if fact.predicate not in predicates:
                    return invalid_output("INAPPLICABLE_FACT")
                if (
                    expected.setdefault(fact.predicate, fact.expected)
                    is not fact.expected
                ):
                    return invalid_output("CONTRADICTORY_FACTS")
            hypotheses.append(
                Hypothesis(
                    hypothesis_id=f"hypothesis-{index}",
                    statement=draft.statement,
                    anchor_objective_id=objective.objective_id,
                    activation_reason=draft.activation_reason,
                    basis_evidence=tuple(
                        dict.fromkeys(aliases[alias] for alias in draft.basis_evidence)
                    ),
                    facts=draft.facts,
                )
            )
        return HypothesisGenerationResult(
            "GENERATED",
            tuple(hypotheses),
            calls=1,
            attempt=attempt,
        )
