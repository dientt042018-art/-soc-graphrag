import json
from collections.abc import Callable
from dataclasses import asdict
from time import perf_counter

from pydantic import ValidationError

from soc_graphrag.infrastructure.llm import LLMError, StructuredClient
from soc_graphrag.modules.query_understanding.investigation_seed import (
    investigation_seed,
)
from soc_graphrag.modules.query_understanding.models import (
    Attempt,
    Interpretation,
    Mode,
    Objective,
    QueryRequest,
    QueryResult,
    State,
    TimeWindow,
)
from soc_graphrag.modules.query_understanding.prompts import build_prompt, output_schema
from soc_graphrag.modules.query_understanding.validator import (
    ObjectiveError,
    clarification_for,
    validate,
)

MAX_RESPONSE_BYTES = 64_000


def _strict_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON key")
        result[key] = value
    return result


def _invalid_constant(_value):
    raise ValueError("Nonfinite JSON constant")


def _parse(text: str) -> Interpretation:
    if len(text.encode("utf-8")) > MAX_RESPONSE_BYTES:
        raise ObjectiveError("OUTPUT_SIZE_LIMIT", repairable=False)
    try:
        json.loads(
            text, object_pairs_hook=_strict_object, parse_constant=_invalid_constant
        )
    except (ValueError, RecursionError):
        raise ObjectiveError("MALFORMED_JSON") from None
    try:
        return Interpretation.model_validate_json(text, strict=True)
    except ValidationError:
        raise ObjectiveError("INVALID_STRUCTURE") from None


def validate_investigation_objectives(
    request: QueryRequest,
    objectives: tuple[Objective, ...],
    *,
    supplementary_time: TimeWindow | None = None,
) -> QueryResult:
    """Create a planner input from internal tasks through the production validator."""
    if request.context.mode is not Mode.INVESTIGATION:
        raise ObjectiveError("INVESTIGATION_MODE_REQUIRED", repairable=False)
    draft = Interpretation(status="READY", objectives=objectives)
    effective, order = validate(draft, request, supplementary_time=supplementary_time)
    return QueryResult(
        request=request,
        mode=request.context.mode,
        status=State.READY,
        objectives=effective,
        execution_order=order,
        supplementary_time=supplementary_time,
    )


class QueryUnderstandingService:
    def __init__(self, client: StructuredClient, *, repair: bool = False):
        self.client = client
        self.repair = repair

    def understand(
        self,
        request: QueryRequest,
        *,
        on_interpretation: Callable[[Interpretation], None] | None = None,
    ) -> QueryResult:
        attempts = []
        repair_code = None
        schema = output_schema()
        for call in range(2 if self.repair else 1):
            system, text = build_prompt(request, repair_code)
            started = perf_counter()
            try:
                response = self.client.generate(system, text, schema)
            except LLMError as exc:
                attempts.append(
                    Attempt(
                        latency_ms=round((perf_counter() - started) * 1000),
                        **asdict(exc.usage),
                    )
                )
                return QueryResult(
                    request=request,
                    mode=request.context.mode,
                    provider_error=exc.code,
                    provider_diagnostic=exc.diagnostic,
                    attempts=tuple(attempts),
                )
            attempts.append(
                Attempt(
                    latency_ms=round((perf_counter() - started) * 1000),
                    **asdict(response.usage),
                )
            )
            try:
                draft = _parse(response.text)
                if on_interpretation is not None:
                    on_interpretation(draft)
                objectives, order = validate(draft, request)
                if seed := investigation_seed(draft, request):
                    objectives, order = validate(seed, request)
                    draft = seed
            except ObjectiveError as exc:
                if self.repair and call == 0 and exc.repairable:
                    repair_code = exc.code
                    continue
                return QueryResult(
                    request=request,
                    mode=request.context.mode,
                    status=exc.status,
                    reason=exc.code,
                    clarification=clarification_for(exc.code, request.context.mode),
                    attempts=tuple(attempts),
                )
            return QueryResult(
                request=request,
                mode=request.context.mode,
                status=State(draft.status),
                objectives=objectives,
                execution_order=order,
                reason=draft.reason,
                clarification=clarification_for(draft.reason, request.context.mode),
                attempts=tuple(attempts),
            )
        raise AssertionError("Structured validation loop did not produce a result")
