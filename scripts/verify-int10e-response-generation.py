"""Run offline checks or explicitly opt in to five synthetic Gemini smoke cases."""

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path
from uuid import UUID

from soc_graphrag.core.config import PROJECT_ROOT
from soc_graphrag.core.llm_config import LLMSettings
from soc_graphrag.modules.graph_retrieval.models import (
    BudgetUsage,
    EvidenceRef,
    ExecutionResult,
    InvestigationEvidenceSet,
    ObjectiveResult,
    StepResult,
)
from soc_graphrag.modules.graphrag.query_models import (
    Mode,
    QueryRequest,
    QueryResult,
    TrustedContext,
)
from soc_graphrag.modules.investigation.models import (
    Assessment,
    Condition,
    ReasoningResult,
    RetrievalStage,
    StageEvidenceRef,
)
from soc_graphrag.modules.response_generation import ResponseService


def fixture(case):
    env = UUID("00000000-0000-4000-8000-000000000001")
    target = UUID("00000000-0000-4000-8000-000000000002")
    mode = Mode.INVESTIGATION if case in ("UC.01", "UC.02") else Mode.QUERY
    settings = {
        "count": (
            "Có bao nhiêu cảnh báo trong phạm vi đã kiểm tra?",
            "COUNT",
            "aggregations",
        ),
        "entities": ("Có những loại thực thể nào?", "ENTITIES", "entities"),
        "correlation": (
            "Căn cứ của tương quan Alert và Flow là gì?",
            "CORRELATIONS",
            "correlations",
        ),
        "UC.01": ("Tóm tắt cuộc điều tra dấu hiệu dò quét.", "EVENTS", "events"),
        "UC.02": ("Tóm tắt hoạt động xác thực đã quan sát.", "EVENTS", "events"),
    }
    question, output, kind = settings[case]
    event = {
        "props": {
            "source_event_type": "alert",
            "class_uid": 2004,
            "analytic_uid": "2024364",
        }
    }
    data = {
        "count": {"count": 7, "complete": True},
        "entities": {
            "props": {"entity_type": "IPAddress", "identity_value": "192.0.2.10"}
        },
        "correlation": {
            "rule": "EC.01",
            "outcome": "IDENTIFIER_MATCH_MS",
            "physical_edge": False,
            "seed_record_id": "synthetic-alert",
            "matched_record_id": "synthetic-flow",
        },
        "UC.01": event,
        "UC.02": {
            "props": {"source_event_type": "ssh_login_accepted", "class_uid": 3002}
        },
    }
    request = QueryRequest(
        question=question,
        context=TrustedContext(
            mode=mode,
            allow_all_sources=True,
            environment_id=env,
            graph_target_id=target,
        ),
    )
    row = EvidenceRef(
        kind=kind, key="synthetic-alert" if case == "UC.01" else "synthetic-one"
    )
    store = {kind: {row.key: data[case]}}
    refs = [row]
    if case in ("correlation", "UC.01"):
        flow = {"props": {"source_event_type": "flow", "class_uid": 4001}}
        store["events"] = {"synthetic-alert": event, "synthetic-flow": flow}
        if case == "correlation":
            refs.append(EvidenceRef(kind="events", key="synthetic-alert"))
        else:
            store["correlations"] = {"synthetic-pair": data["correlation"]}
            refs.append(EvidenceRef(kind="correlations", key="synthetic-pair"))
        refs.append(EvidenceRef(kind="events", key="synthetic-flow"))
    query = QueryResult(request=request, mode=mode, status="READY")
    execution = ExecutionResult(
        status="COMPLETE",
        mode=mode,
        environment_id=str(env),
        graph_target_id=str(target),
        evidence_set=InvestigationEvidenceSet.model_validate(store),
        steps=(
            StepResult(
                step_id="first",
                objective_id="first",
                operation="Fixture",
                status="COMPLETE",
                evidence=tuple(refs),
            ),
        ),
        objectives=(
            ObjectiveResult(
                step_id="first",
                objective_id="first",
                output=output,
                status="COMPLETE",
                exact_count=7 if case == "count" else None,
                evidence=tuple(refs),
            ),
        ),
        budget=BudgetUsage(tool_calls=1, max_tool_calls=100),
    )
    assessments = ()
    if case == "UC.01":
        assessments = (
            Assessment(
                hypothesis_id="H01",
                activation_reason="OBSERVED",
                status="SUPPORTED",
                retrieval_coverage="COMPLETE_FOR_REQUIREMENTS",
                conditions=(
                    Condition(
                        requirement="APPROVED_ALERT_SIGNATURE",
                        expected=True,
                        observed=True,
                        met=True,
                    ),
                    Condition(
                        requirement="EC01_MATCHING_FLOW",
                        expected=True,
                        observed=True,
                        met=True,
                    ),
                ),
                supporting_evidence=tuple(
                    StageEvidenceRef(stage=1, kind=r.kind, key=r.key) for r in refs
                ),
                missing_evidence=(),
                limitations=("Heuristic support does not establish a port scan.",),
            ),
        )
    return ReasoningResult(
        catalog_version="1.0.0",
        query=query,
        stages=(RetrievalStage(number=1, execution=execution),),
        status="COMPLETE",
        tool_calls=1,
        assessments=assessments,
    )


def live() -> dict:
    settings = LLMSettings()
    if not settings.gemini_api_key.get_secret_value().strip():
        return {
            "outcome": "BLOCKED",
            "reason": "NOT_CONFIGURED",
            "calls": 0,
            "semantic_review": "NOT_RUN",
        }
    service = ResponseService.from_settings(settings)
    rows = {}
    for case in ("count", "entities", "correlation", "UC.01", "UC.02"):
        reasoning = fixture(case)
        result = service.generate(
            reasoning.query,
            reasoning.stages,
            reasoning.status,
            hypotheses=reasoning.hypotheses,
            assessments=reasoning.assessments,
        )
        rows[case] = {
            "status": result.status,
            "generation": result.generation.model_dump(mode="json"),
            "answer": result.answer,
            "findings": [f.model_dump(mode="json") for f in result.findings],
            "citations": [c.code for c in result.citations],
            "exact_counts": [
                o.exact_count for o in result.coverage if o.exact_count is not None
            ],
            "hypotheses": {a.hypothesis_id: a.status for a in result.assessments},
        }
        if result.generation.error in (
            "RATE_LIMIT",
            "AUTHENTICATION",
            "NOT_CONFIGURED",
        ):
            break
    completed = sum(r["status"] == "GENERATED" for r in rows.values())
    return {
        "outcome": "PASS_AUTOMATED"
        if completed == 5
        else "PARTIAL"
        if completed
        else "BLOCKED",
        "calls": sum(r["generation"]["calls"] for r in rows.values()),
        "cases": rows,
        "fixture": "SYNTHETIC",
        "semantic_review": "PENDING_REVIEW" if completed else "NOT_RUN",
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--live",
        action="store_true",
        help="Explicitly authorize sending five synthetic prompts to Gemini",
    )
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()
    test = subprocess.run(
        [
            sys.executable,
            "-B",
            "-m",
            "pytest",
            "backend/tests/test_int10e_response_generation.py",
            "-q",
            "--tb=short",
        ],
        cwd=PROJECT_ROOT,
        text=True,
        capture_output=True,
        check=False,
    )
    passed = re.search(r"(\d+) passed", test.stdout)
    offline = {
        "outcome": "PASS" if test.returncode == 0 and passed else "FAIL",
        "passed": int(passed[1]) if passed else 0,
    }
    if offline["outcome"] == "FAIL":
        print(test.stdout, file=sys.stderr)
    result = (
        live()
        if args.live and offline["outcome"] == "PASS"
        else {
            "outcome": "NOT_RUN",
            "calls": 0,
            "semantic_review": "NOT_RUN",
        }
    )
    text = (
        json.dumps({"offline": offline, "live": result}, indent=2, ensure_ascii=False)
        + "\n"
    )
    if args.json:
        args.json.write_text(text, encoding="utf-8", newline="\n")
    else:
        print(text, end="")
    return (
        0
        if offline["outcome"] == "PASS"
        and result["outcome"] in ("NOT_RUN", "PASS_AUTOMATED")
        else 2
    )


if __name__ == "__main__":
    raise SystemExit(main())
