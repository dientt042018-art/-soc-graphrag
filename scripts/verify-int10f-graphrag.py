"""Verify INT.10F offline, with read-only Development, or with explicit live approval."""

import argparse
import json
import re
import runpy
import subprocess
import sys
from pathlib import Path

from soc_graphrag.core.config import PROJECT_ROOT
from soc_graphrag.core.llm_config import LLMSettings
from soc_graphrag.infrastructure.llm import StructuredResponse
from soc_graphrag.modules.graphrag import GraphRAGRequest, GraphRAGService, open_runtime
from soc_graphrag.modules.graphrag.context import ContextError
from soc_graphrag.modules.knowledge_graph.retrieval_rules_v21 import compare_flow
from soc_graphrag.modules.knowledge_graph.retrieval_v21 import _event_view

INT09B = runpy.run_path(str(Path(__file__).with_name("verify-int09b-graph-query.py")))
INT09C = runpy.run_path(
    str(Path(__file__).with_name("verify-int09c-evidence-retrieval.py"))
)


def objective(identifier, event_type=None, *, output="EVENTS", subject=None, seed=None):
    fields = {"source_event_type": event_type} if event_type else {}
    refs = (
        [{"kind": "LITERAL", "value_type": subject[0], "value": subject[1]}]
        if subject
        else []
    )
    if seed:
        fields["correlation_rule"] = "EC.01"
        refs.append(
            {"kind": "OBJECTIVE", "objective_id": seed, "result_type": "EVENTS"}
        )
    return {
        "objective_id": identifier,
        "goal": "Find requested evidence",
        "subjects": refs,
        "constraints": fields,
        "depends_on": [seed] if seed else [],
        "expected_output": output,
    }


def suite():
    ip, account = "172.19.131.174", "jhall"
    alert = objective("alert", "alert")
    return (
        (
            "F01",
            "Có bao nhiêu cảnh báo trong phạm vi đã chọn?",
            "QUERY",
            "sensor",
            [objective("count_alert", "alert", output="COUNT")],
        ),
        (
            "F02",
            f"Liệt kê các hoạt động truy cập web của IP {ip}.",
            "QUERY",
            "host",
            [objective("http", "http_request", subject=("IP", ip))],
        ),
        (
            "F03",
            "Căn cứ nào cho thấy cảnh báo có liên quan đến hoạt động mạng?",
            "QUERY",
            "sensor",
            [alert, objective("flow_match", output="CORRELATIONS", seed="alert")],
        ),
        (
            "F04",
            f"Điều tra dấu hiệu dò quét của IP {ip}.",
            "INVESTIGATION",
            "sensor",
            [objective("alert", "alert", subject=("IP", ip))],
        ),
        (
            "F05",
            f"Điều tra hoạt động xác thực của tài khoản {account}.",
            "INVESTIGATION",
            "host",
            [objective("ssh", "ssh_login_accepted", subject=("USERNAME", account))],
        ),
    )


class MockClient:
    def __init__(self, objectives, case=None):
        self.draft = {"status": "READY", "objectives": objectives}
        self.calls = 0
        self.case = case

    def generate(self, system, text, schema):
        self.calls += 1
        if "objectives" in schema.get("properties", {}):
            return StructuredResponse(json.dumps(self.draft))
        payload = json.loads(text)
        if "hypotheses" in schema.get("properties", {}):
            basis = next(
                (
                    code
                    for code, row in payload["initial_evidence"].items()
                    if row.get("event_type") == "alert"
                    and row.get("analytic_uid") == "2024364"
                ),
                None,
            )
            hypotheses = (
                [
                    {
                        "statement": "Cảnh báo có thể có luồng mạng tương quan.",
                        "activation_reason": "OBSERVED",
                        "basis_evidence": [basis],
                        "facts": [
                            {"predicate": predicate, "expected": True}
                            for predicate in (
                                "APPROVED_ALERT_SIGNATURE",
                                "EC01_MATCHING_FLOW",
                            )
                        ],
                    }
                ]
                if basis and self.case == "F04"
                else []
            )
            return StructuredResponse(json.dumps({"hypotheses": hypotheses}))
        citations = list(payload["evidence"])[:6]
        counts = [
            o["exact_count"]
            for o in payload["objectives"]
            if o.get("exact_count") is not None
        ]
        answer = (
            f"Số đếm trong phạm vi đã kiểm tra là {counts[0]}."
            if counts
            else "Tổng hợp bằng chứng trong phạm vi đã kiểm tra."
        )
        if citations:
            answer += " " + " ".join(f"[{code}]" for code in citations)
        response = {"answer": answer}
        if "findings" in schema["properties"]:
            response["findings"] = []
        return StructuredResponse(json.dumps(response))


def expected(runtime, context, initial, case):
    graph = runtime.evidence(context).graph
    first = initial[0]
    literal = first["subjects"][0] if first["subjects"] else None
    kwargs = {
        "scope": context.selected_scope,
        "source_event_type": first["constraints"]["source_event_type"],
    }
    if literal:
        kwargs[
            "observed_ip" if literal["value_type"] == "IP" else "observed_account"
        ] = literal["value"]
    rows = INT09B["all_pages"](graph.events, **kwargs)
    ids = {row["props"]["record_id"] for row in rows}
    pairs = set()
    if case in ("F03", "F04"):
        flows = INT09B["all_pages"](
            graph.events, scope=context.selected_scope, source_event_type="flow"
        )
        pairs = {
            (a["props"]["record_id"], f["props"]["record_id"])
            for a in rows
            for f in flows
            if compare_flow(_event_view(a), _event_view(f)) == "IDENTIFIER_MATCH_MS"
        }
    return ids, pairs


def verify_case(runtime, result, case, initial):
    stages = (
        tuple(s.execution for s in result.reasoning.stages if s.execution)
        if result.reasoning
        else ()
    )
    response = result.response
    if not stages or response is None or result.status not in ("COMPLETE", "PARTIAL"):
        return {"verified": False}
    expected_ids, expected_pairs = expected(runtime, result.context, initial, case)
    if case == "F01":
        counts = [o.exact_count for o in response.coverage if o.exact_count is not None]
        return {
            "verified": len(expected_ids) in counts,
            "reference_event_count": len(expected_ids),
            "exact_counts": counts,
        }
    ids = {key for stage in stages for key in stage.evidence_set.events}
    pairs = {
        (p["seed_record_id"], p["matched_record_id"])
        for stage in stages
        for p in stage.evidence_set.correlations.values()
        if p["rule"] == "EC.01"
    }
    checks = {
        "F02": ids == expected_ids,
        "F03": pairs == expected_pairs and expected_ids <= ids,
        "F04": pairs == expected_pairs
        and expected_ids <= ids
        and {c.reference.stage for c in response.citations} == {1, 2}
        and any(
            a.status == "SUPPORTED"
            and any(
                c.requirement == "EC01_MATCHING_FLOW" and c.met for c in a.conditions
            )
            for a in response.assessments
        ),
        "F05": expected_ids <= ids and not response.assessments,
    }
    return {
        "verified": bool(expected_ids) and checks[case],
        "reference_event_count": len(expected_ids),
        "retrieved_event_count": len(ids),
        "reference_pair_count": len(expected_pairs),
        "pair_count": len(pairs),
    }


def verify_runtime(args):
    if args.live and not args.allow_cloud_data:
        return {
            "outcome": "BLOCKED",
            "reason": "CLOUD_APPROVAL_REQUIRED",
            "gemini_calls": 0,
        }
    if args.live and not LLMSettings().gemini_api_key.get_secret_value().strip():
        return {
            "outcome": "BLOCKED",
            "reason": "GEMINI_NOT_CONFIGURED",
            "gemini_calls": 0,
        }
    cases = {}
    try:
        with open_runtime(
            replay_plan=args.replay_plan, replay_dataset=args.replay_dataset
        ) as runtime:
            target = runtime.catalog.target_id
            db = runtime.sync.state.database
            snapshot = INT09C["state"]
            before, audit = snapshot(db), runtime.sync.verify_target(target)
            if audit.pending or audit.findings or audit.present != audit.confirmed:
                raise ContextError("TARGET_AUDIT_FAILED")
            live_service = (
                runtime.live_service(cloud_approved=True) if args.live else None
            )
            for case, question, mode, kind, objectives in suite():
                scope = f"{kind}:intranet_server"
                req = GraphRAGRequest(
                    question=question,
                    mode=mode,
                    allow_all_sources=True,
                    allowed_scopes=(scope,),
                )
                mock = MockClient(objectives, case)
                service = live_service or GraphRAGService(
                    runtime.catalog,
                    runtime.evidence,
                    mock,
                    provider="mock",
                    model="fixture",
                )
                result = service.run(req)
                response = result.response
                business = verify_case(runtime, result, case, objectives)
                cases[case] = {
                    "status": result.status,
                    "response_status": response.status if response else None,
                    "business_verified": business["verified"],
                    "business": business,
                    "citation_count": len(response.citations) if response else 0,
                    "citation_stages": sorted(
                        {c.reference.stage for c in response.citations}
                    )
                    if response
                    else [],
                    "assessment_statuses": {
                        a.hypothesis_id: a.status for a in response.assessments
                    }
                    if response
                    else {},
                    "metrics": result.metrics.model_dump(),
                    "diagnostics": result.diagnostics,
                }
                if args.live and response:
                    cases[case].update(
                        answer=response.answer,
                        findings=[f.model_dump() for f in response.findings],
                        citation_kinds={
                            c.code: c.reference.kind for c in response.citations
                        },
                    )
                if set(result.diagnostics) & {
                    "RATE_LIMIT",
                    "AUTHENTICATION",
                    "NOT_CONFIGURED",
                }:
                    break
            preserved = (
                snapshot(db) == before and runtime.sync.verify_target(target) == audit
            )
    except ContextError as exc:
        return {
            "outcome": "PARTIAL" if cases else "BLOCKED",
            "reason": str(exc),
            "cases": cases,
            "gemini_calls": sum(
                row["metrics"]["gemini_calls"] for row in cases.values()
            ),
        }
    passed = (
        len(cases) == 5
        and preserved
        and all(
            row["business_verified"]
            and row["response_status"] == "GENERATED"
            and row["citation_count"] > 0
            and row["metrics"]["llm_calls"] <= (3 if case in ("F04", "F05") else 2)
            and row["metrics"]["retrieval_tool_calls"] <= 100
            for case, row in cases.items()
        )
    )
    return {
        "outcome": ("PASS_AUTOMATED" if args.live else "PASS")
        if passed
        else "PARTIAL"
        if args.live
        else "FAIL",
        "state_preserved": preserved,
        "cases": cases,
        "gemini_calls": sum(row["metrics"]["gemini_calls"] for row in cases.values()),
        "semantic_review": "PENDING_REVIEW" if args.live and cases else "NOT_RUN",
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--runtime", action="store_true")
    modes.add_argument("--live", action="store_true")
    parser.add_argument("--allow-cloud-data", action="store_true")
    parser.add_argument("--replay-plan", type=Path)
    parser.add_argument("--replay-dataset", type=Path)
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()
    test = subprocess.run(
        [
            sys.executable,
            "-B",
            "-m",
            "pytest",
            "backend/tests/test_int10f_graphrag_integration.py",
            "-q",
            "--tb=short",
        ],
        cwd=PROJECT_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    passed = re.search(r"(\d+) passed", test.stdout)
    offline = {
        "outcome": "PASS" if test.returncode == 0 and passed else "FAIL",
        "passed": int(passed[1]) if passed else 0,
    }
    if offline["outcome"] == "FAIL":
        print(test.stdout, file=sys.stderr)
    report = {
        "offline": offline,
        "runtime": {"outcome": "NOT_RUN"},
        "live": {"outcome": "NOT_RUN", "gemini_calls": 0},
    }
    result = None
    if offline["outcome"] == "PASS" and (args.runtime or args.live):
        result = verify_runtime(args)
        report["live" if args.live else "runtime"] = result
    text = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    if args.json:
        args.json.write_text(text, encoding="utf-8", newline="\n")
    else:
        print(text, end="")
    return (
        0
        if offline["outcome"] == "PASS"
        and (result is None or result["outcome"] in ("PASS", "PASS_AUTOMATED"))
        else 2
    )


if __name__ == "__main__":
    raise SystemExit(main())
