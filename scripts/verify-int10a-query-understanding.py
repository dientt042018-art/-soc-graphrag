"""Verify query understanding without executing evidence retrieval."""

import argparse
import json
from dataclasses import asdict
from hashlib import sha256
from pathlib import Path
from statistics import mean
from uuid import UUID

from pydantic import ValidationError
from soc_graphrag.core.config import PROJECT_ROOT
from soc_graphrag.core.llm_config import LLMSettings
from soc_graphrag.infrastructure.llm import GeminiClient, LLMError, StructuredResponse
from soc_graphrag.modules.graphrag.prompts import output_schema
from soc_graphrag.modules.graphrag.query_models import (
    Interpretation,
    Mode,
    ObjectiveSubject,
    QueryRequest,
    QueryResult,
    State,
    TimeWindow,
    TrustedContext,
)
from soc_graphrag.modules.graphrag.query_understanding import QueryUnderstandingService
from soc_graphrag.modules.graphrag.validator import validate

DEMO_QUESTION = "List DNS events."
DEMO_DRAFT = {
    "status": "READY",
    "objectives": [
        {
            "objective_id": "dns",
            "subjects": [],
            "constraints": {"source_event_type": "dns"},
            "expected_output": "EVENTS",
        }
    ],
}
SYNTHETIC_ENV = UUID("11111111-1111-4111-8111-111111111111")
SYNTHETIC_TARGET = UUID("11111111-1111-4111-8111-111111111112")
SYNTHETIC_SOURCE = UUID("11111111-1111-4111-8111-111111111113")
EVALUATION = PROJECT_ROOT / "resources/query_understanding/evaluation.json"
SMOKE_CASES = ("Q01", "Q12", "Q21", "Q34", "Q45")
SIMPLE_SCHEMA = {
    "type": "object",
    "properties": {"status": {"type": "string", "enum": ["CONNECTION_OK"]}},
    "required": ["status"],
}


class MockClient:
    def __init__(self, text):
        self.text = text

    def generate(self, _system, _input, _schema):
        return StructuredResponse(self.text)


def score(result: QueryResult, expected: dict) -> dict[str, bool]:
    objectives = result.objectives

    def matches(actual, required):
        return (
            actual.expected_output == required["expected_output"]
            and required.get("constraints", {}).items()
            <= actual.constraints.model_dump(mode="json").items()
            and set(required.get("subjects", ()))
            <= {getattr(subject, "value", None) for subject in actual.subjects}
        )

    checks = {
        "status": result.status == expected["status"],
        "structured_output": result.status not in (None, State.INVALID_OUTPUT),
    }
    if "reason" in expected:
        checks["reason"] = result.reason == expected["reason"]
    if expected["status"] == "READY":
        constraints = expected.get("objectives", ())
        checks.update(
            output_coverage=all(
                any(
                    obj.expected_output == item["expected_output"] for obj in objectives
                )
                for item in constraints
            ),
            constraint_and_subject_preservation=all(
                any(matches(obj, item) for obj in objectives) for item in constraints
            ),
            objective_count=(
                len(objectives) == expected["exact_objectives"]
                if "exact_objectives" in expected
                else len(objectives) >= expected.get("min_objectives", 1)
            ),
            dependency_validity=result.status is State.READY,
        )
        if expected.get("dependency"):
            checks["required_dependency"] = any(
                isinstance(subject, ObjectiveSubject)
                for item in objectives
                for subject in item.subjects
            )
    return checks


def run_evaluation(service, *, full: bool):
    document = json.loads(EVALUATION.read_bytes())
    if not document.get("synthetic") or len(document["cases"]) != 50:
        raise ValueError("Expected the reviewed synthetic evaluation set")
    cases = (
        document["cases"]
        if full
        else [case for case in document["cases"] if case["id"] in SMOKE_CASES]
    )
    results = []
    for case in cases:
        extra = case["context"]
        context = TrustedContext(
            mode=case["mode"],
            environment_id=SYNTHETIC_ENV,
            graph_target_id=SYNTHETIC_TARGET,
            allow_all_sources=True,
            selected_source_id=SYNTHETIC_SOURCE if extra.get("select_source") else None,
        )
        result = service.understand(
            QueryRequest(
                question=case["question"], context=context, time=extra.get("time")
            )
        )
        checks = score(result, case["expected"])
        results.append(
            {
                "id": case["id"],
                "category": case["category"],
                "status": result.status,
                "reason": result.reason,
                "provider_error": result.provider_error,
                "provider_diagnostic": asdict(result.provider_diagnostic)
                if result.provider_diagnostic
                else None,
                "criterion_results": checks,
                "passed": all(checks.values()),
                "attempts": [attempt.model_dump() for attempt in result.attempts],
            }
        )
        if result.provider_error in {
            "NOT_CONFIGURED",
            "RATE_LIMIT",
            "AUTHENTICATION",
            "CONNECTION",
            "API_FAILURE",
            "TIMEOUT",
        }:
            break
    completed = sum(item["provider_error"] is None for item in results)
    passed = sum(item["passed"] for item in results)
    attempts = [attempt for item in results for attempt in item["attempts"]]
    criteria = {}
    for item in results:
        for key, good in item["criterion_results"].items():
            totals = criteria.setdefault(key, {"pass": 0, "total": 0})
            totals["pass"] += int(good)
            totals["total"] += 1
    usage = {}
    for key in ("input_tokens", "output_tokens", "total_tokens"):
        reported = [a[key] for a in attempts if a[key] is not None]
        usage[key] = {
            "reported_attempts": len(reported),
            "sum": sum(reported) if reported else None,
        }
    return {
        "provider": "gemini",
        "requested": len(cases),
        "attempted": len(results),
        "completed": completed,
        "passed": passed,
        "outcome": (
            "BLOCKED"
            if not completed
            else "PARTIAL"
            if completed < len(cases)
            else "PASS"
            if passed == len(cases)
            else "FAIL"
        ),
        "criteria": criteria,
        "mean_latency_ms": round(mean(a["latency_ms"] for a in attempts), 2)
        if attempts
        else None,
        "token_usage": usage,
        "cases": results,
    }


def run_probe(client: GeminiClient, stage: str, *, original_schema: bool) -> dict:
    report = {
        "provider": "gemini",
        "probe": stage,
        "model": client.settings.llm_model,
        "api_version": client.settings.llm_api_version,
    }
    if stage == "q01":
        q01 = next(
            row
            for row in json.loads(EVALUATION.read_bytes())["cases"]
            if row["id"] == "Q01"
        )
        context = TrustedContext(
            mode=q01["mode"],
            environment_id=SYNTHETIC_ENV,
            graph_target_id=SYNTHETIC_TARGET,
            allow_all_sources=True,
        )
        result = QueryUnderstandingService(client).understand(
            QueryRequest(question=q01["question"], context=context),
        )
        checks = score(result, q01["expected"])
        return report | {
            "outcome": "BLOCKED"
            if result.provider_error
            else "PASS"
            if all(checks.values())
            else "FAIL",
            "status": result.status,
            "reason": result.reason,
            "provider_error": result.provider_error,
            "provider_diagnostic": asdict(result.provider_diagnostic)
            if result.provider_diagnostic
            else None,
            "checks": checks,
            "attempts": [attempt.model_dump() for attempt in result.attempts],
        }

    simple = stage != "adapter-schema"
    schema = (
        SIMPLE_SCHEMA
        if simple
        else output_schema(include_grammar_bounds=original_schema)
    )
    text = (
        'Return exactly {"status":"CONNECTION_OK"}.'
        if simple
        else "Return NEEDS_CLARIFICATION for an ambiguous synthetic request, with no objectives "
        "and reason AMBIGUOUS_REQUEST."
    )
    schema_bytes = json.dumps(schema, separators=(",", ":"), sort_keys=True).encode()
    report |= {
        "schema_sha256": sha256(schema_bytes).hexdigest(),
        "schema_bytes": len(schema_bytes),
    }
    try:
        response = client.generate(
            "Return only the requested JSON object.",
            text,
            schema,
            minimal=stage == "sdk-simple",
        )
    except LLMError as exc:
        return report | {
            "outcome": "BLOCKED",
            "provider_error": exc.code,
            "token_usage": asdict(exc.usage),
            "provider_diagnostic": asdict(exc.diagnostic) if exc.diagnostic else None,
        }
    try:
        if simple:
            passed = json.loads(response.text) == {"status": "CONNECTION_OK"}
        else:
            draft = Interpretation.model_validate_json(response.text, strict=True)
            context = TrustedContext(
                mode=Mode.QUERY,
                environment_id=SYNTHETIC_ENV,
                graph_target_id=SYNTHETIC_TARGET,
                allow_all_sources=True,
            )
            validate(draft, QueryRequest(question=text, context=context))
            passed = (
                draft.status == "NEEDS_CLARIFICATION"
                and draft.reason == "AMBIGUOUS_REQUEST"
            )
    except (ValueError, RecursionError):
        passed = False
    return report | {
        "outcome": "PASS" if passed else "FAIL",
        "token_usage": asdict(response.usage),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--question")
    parser.add_argument("--mode", choices=list(Mode), default=Mode.QUERY)
    parser.add_argument("--environment-id", type=UUID)
    parser.add_argument("--target-id", type=UUID)
    parser.add_argument("--allow-all-sources", action="store_true")
    parser.add_argument("--allowed-source", type=UUID, action="append", default=[])
    parser.add_argument("--selected-source", type=UUID)
    parser.add_argument("--allowed-scope", action="append", default=[])
    parser.add_argument("--selected-scope")
    parser.add_argument("--start-ms", type=int)
    parser.add_argument("--end-ms", type=int)
    provider = parser.add_mutually_exclusive_group()
    provider.add_argument("--live", action="store_true")
    provider.add_argument("--mock-response", type=Path)
    parser.add_argument(
        "--evaluate",
        action="store_true",
        help="Run a five-case synthetic Gemini smoke test",
    )
    parser.add_argument(
        "--full", action="store_true", help="Run all fifty synthetic evaluation cases"
    )
    parser.add_argument(
        "--probe",
        choices=("sdk-simple", "adapter-simple", "adapter-schema", "q01"),
        help="Run one synthetic diagnostic request with --live",
    )
    parser.add_argument(
        "--original-schema",
        action="store_true",
        help="Include the previous grammar bounds for --probe adapter-schema",
    )
    args = parser.parse_args()
    if (
        args.full
        and not args.evaluate
        or args.evaluate
        and (not args.live or args.question)
    ):
        parser.error(
            "Evaluation requires --live and uses single-pass synthetic questions. Use --full with --evaluate."
        )
    if args.probe and (not args.live or args.evaluate or args.question):
        parser.error("--probe requires --live and uses one synthetic request")
    if args.original_schema and args.probe != "adapter-schema":
        parser.error("--original-schema requires --probe adapter-schema")
    if (
        args.live
        and not (args.evaluate or args.probe)
        and not (args.question and args.environment_id and args.target_id)
    ):
        parser.error(
            "Live single-question runs require a non-sensitive question and trusted environment and target IDs."
        )
    if (
        not args.live
        and not args.mock_response
        and args.question not in (None, DEMO_QUESTION)
    ):
        parser.error(
            "Supply --mock-response for a question other than the built-in DNS example."
        )
    try:
        client = (
            GeminiClient(LLMSettings())
            if args.live
            else MockClient(
                args.mock_response.read_text(encoding="utf-8")
                if args.mock_response
                else json.dumps(DEMO_DRAFT),
            )
        )
        if args.probe:
            report = run_probe(client, args.probe, original_schema=args.original_schema)
            print(json.dumps(report, indent=2))
            return {"PASS": 0, "FAIL": 2, "BLOCKED": 3}[report["outcome"]]
        service = QueryUnderstandingService(client)
        if args.evaluate:
            result = run_evaluation(service, full=args.full)
            print(json.dumps(result, indent=2))
            return {"PASS": 0, "FAIL": 2, "PARTIAL": 3, "BLOCKED": 3}[result["outcome"]]
        context = TrustedContext(
            mode=args.mode,
            environment_id=args.environment_id or SYNTHETIC_ENV,
            graph_target_id=args.target_id or SYNTHETIC_TARGET,
            allow_all_sources=args.allow_all_sources
            or (not args.live and not args.allowed_source),
            allowed_source_ids=tuple(args.allowed_source),
            selected_source_id=args.selected_source,
            allowed_scopes=tuple(args.allowed_scope),
            selected_scope=args.selected_scope,
        )
        window = (
            None
            if args.start_ms is None and args.end_ms is None
            else TimeWindow(
                start_ms=args.start_ms,
                end_ms=args.end_ms,
            )
        )
        result = service.understand(
            QueryRequest(
                question=args.question or DEMO_QUESTION, context=context, time=window
            )
        )
    except (ValidationError, OSError, ValueError):
        parser.error("Invalid request, trusted settings, or input file")
    excluded = {"request"} if args.live and result.provider_error else set()
    print(
        json.dumps(
            {
                "provider": "gemini" if args.live else "mock",
                **result.model_dump(mode="json", exclude=excluded),
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 3 if result.provider_error else 0 if result.status is State.READY else 2


if __name__ == "__main__":
    raise SystemExit(main())
