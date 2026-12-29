"""Capture a Workspace-native live run and its independently queried evidence."""

import argparse
import json
import time
from pathlib import Path

import httpx
from soc_graphrag.api.graphrag import WorkspaceQuery, build_request, workspace_runtime
from soc_graphrag.core.config import PROJECT_ROOT, Settings
from soc_graphrag.infrastructure.neo4j import open_driver
from soc_graphrag.modules.graphrag.query_models import QueryRequest
from soc_graphrag.modules.graphrag.runtime import open_runtime

SMOKE = [
    "U01",
    "U02",
    "U05",
    "U06",
    "U10",
    "U15",
    "U20",
    "U22",
    "U28",
    "U33",
    "U40",
    "U48",
]
LIMITS = {
    "U41": "Relative time lacks a benchmark reference clock and timezone.",
    "U42": "No alert was selected or named.",
    "U45": "No shift start is supplied.",
    "U46": "Original IDS rules are outside the event graph.",
    "U47": "The dataset does not establish HR records or access authorization.",
    "U48": "DNS event metadata does not establish packet content or exfiltration.",
    "U49": "Workspace has no live threat intelligence retrieval.",
    "U50": "Workspace retrieval is read-only and has no firewall action.",
}
KINDS = {
    "alert": "U01 U02 U06 U07 U08 U12 U13 U15 U18 U20 U41",
    "flow": "U03 U06 U07 U08 U09 U12 U13 U18 U19 U20 U42",
    "dns": "U09 U19 U48",
    "http_request": "U04 U05 U11 U14 U15 U16 U17 U35 U43",
    "ssh_login_accepted": "U16 U21 U22 U23 U25 U26 U27 U31 U32 U33 U34 U35 U36 U37 U38 U39 U40 U44 U45",
    "user_auth": "U16 U17 U24 U25 U26 U27 U29 U32 U33 U34 U36 U39 U44",
    "user_acct": "U16 U17 U25 U26 U27 U30 U32 U33 U36 U44",
    "user_start": "U16 U17 U25 U26 U27 U32 U33 U36 U38 U44",
}
IP_CASES = {
    "172.19.131.174": "U02 U04 U05 U06 U14 U15 U17 U20 U35 U43",
    "10.143.2.4": "U03",
    "192.0.2.42": "U11",
}
ACCOUNT_CASES = {
    "jhall": "U22 U23 U25 U26 U27 U31 U33 U35 U36 U38 U40 U44",
    "ait": "U28 U37",
}


def evidence(tx, context, window):
    """Direct Cypher, independent of planner and retrieval executor."""
    return [
        dict(row)
        for row in tx.run(
            """
            MATCH (e:Event)
            WHERE e.environment_id=$env
              AND ($all OR e.source_id IN $sources)
              AND ($source IS NULL OR e.source_id=$source)
              AND ($scope IS NULL OR $scope IN
                   [e.sensor_scope,e.host_scope,e.account_observation_scope])
              AND ($scope IS NOT NULL OR size($scopes)=0 OR
                   any(s IN $scopes WHERE s IN
                       [e.sensor_scope,e.host_scope,e.account_observation_scope]))
              AND ($start IS NULL OR e.record_time_ms >= $start)
              AND ($end IS NULL OR e.record_time_ms <= $end)
            OPTIONAL MATCH (e)-[r]->(n:Entity)
            RETURN e.record_id AS id,e.source_event_type AS kind,
              e.record_time_ms AS time,e.source_id AS source,e.host_scope AS host,
              e.sensor_scope AS sensor,e.account_observation_scope AS account_scope,
              e.status_id AS status,e.src_ip AS src,e.dst_ip AS dst,
              e.native_flow_id AS flow,e.native_protocol AS protocol,
              e.src_port AS src_port,e.dst_port AS dst_port,
              e.start_time_ms AS flow_start,e.end_time_ms AS flow_end,
              e.sshd_pid AS ssh_pid,e.audit_pid AS audit_pid,e.account_label AS account,
              e.finding_title AS title,e.dns_query_name AS dns,e.request_path AS path,
              e.http_method AS method,e.response_code AS response,
              collect({role:type(r),id:n.entity_id,value:n.identity_value}) AS links
            ORDER BY time,id
            """,
            env=str(context.environment_id),
            all=context.allow_all_sources,
            sources=list(map(str, context.allowed_source_ids)),
            source=str(context.selected_source_id)
            if context.selected_source_id
            else None,
            scope=context.selected_scope,
            scopes=list(context.allowed_scopes),
            start=window.start_ms if window else None,
            end=window.end_ms if window else None,
        )
    ]


def relevant(case, row):
    kind = row["kind"]
    if case != "U10" and case != "U28" and case not in KINDS.get(kind, "").split():
        return False
    values = {link["value"] for link in row["links"]}
    for ip, cases in IP_CASES.items():
        if (
            case in cases.split()
            and (
                kind in {"alert", "http_request"} or (kind == "flow" and case == "U03")
            )
            and ip not in (row["src"], row["dst"])
            and ip not in values
        ):
            return False
    for account, cases in ACCOUNT_CASES.items():
        if (
            case in cases.split()
            and case not in {"U26", "U27", "U33", "U36"}
            and row["account"] != account
            and account not in values
        ):
            return False
    if case in {"U24", "U29", "U34", "U39"} and kind == "user_auth":
        return row["status"] == 2
    if case == "U30":
        return row["status"] == 1
    return True


def preflight():
    settings = Settings()
    fixture = (
        PROJECT_ROOT / "resources/query_understanding/soc_business_evaluation_v2.json"
    )
    cases = json.loads(fixture.read_text(encoding="utf-8"))["cases"]
    with (
        workspace_runtime(settings, open_runtime) as runtime,
        open_driver(settings) as driver,
        driver.session(database="neo4j", default_access_mode="READ") as session,
    ):
        audit = runtime.sync.verify_target(runtime.catalog.target_id)
        if audit.pending or audit.findings or audit.confirmed != audit.present:
            raise RuntimeError("Target audit failed")
        prepared = {}
        for case in cases:
            case_id = case["case_id"]
            query = QueryRequest.model_validate(case["request"])
            original = query.context
            body = WorkspaceQuery(
                question=query.question,
                mode=original.mode,
                environment_id=original.environment_id,
                source_ids=[original.selected_source_id]
                if original.selected_source_id
                else [],
                scope=original.selected_scope,
                time=query.time,
                cloud_approved=True,
            )
            actual = runtime.catalog.resolve(build_request(body, runtime.catalog))
            if (
                actual.graph_target_id != original.graph_target_id
                or actual.environment_id != original.environment_id
                or actual.selected_source_id != original.selected_source_id
                or (
                    original.selected_scope
                    and actual.selected_scope != original.selected_scope
                )
            ):
                classification = "UNSAFE_OR_UNREPRESENTABLE"
                effect = "Workspace could not retain an explicit selection."
            elif actual.selected_scope != original.selected_scope:
                classification = "SEMANTIC_DIFFERENCE"
                effect = (
                    "Workspace selected the sole catalog scope of the selected source."
                )
            elif (
                not original.selected_scope
                and actual.allowed_scopes != original.allowed_scopes
            ):
                classification = "SEMANTIC_DIFFERENCE"
                effect = "Discovery is bounded by the active Workspace catalog scopes."
            else:
                classification = "EQUIVALENT"
                effect = "The selected scope remains the query bound."
            rows = session.execute_read(evidence, actual, query.time)
            candidates = [row for row in rows if relevant(case_id, row)]
            prepared[case_id] = {
                "fixture_context": case["request"]["context"],
                "workspace_request": body.model_dump(mode="json"),
                "effective_context": actual.model_dump(mode="json"),
                "effective_time": body.model_dump(mode="json")["time"],
                "context_differences": sorted(
                    key
                    for key in type(actual).model_fields
                    if getattr(actual, key) != getattr(original, key)
                ),
                "context_classification": classification,
                "context_effect": effect,
                "expected": {
                    "semantic_rubric": case["required_semantics"],
                    "limit": LIMITS.get(case_id),
                    "candidate_evidence": candidates,
                    "candidate_counts": {
                        kind: sum(row["kind"] == kind for row in candidates)
                        for kind in sorted({row["kind"] for row in candidates})
                    },
                },
            }
        return {
            "target": str(runtime.catalog.target_id),
            "events": audit.present,
            "policy": runtime.sync.artifacts.reference.sha256,
            "cases": prepared,
        }


def run(output):
    output.mkdir(parents=True, exist_ok=True)
    if (output / "live.jsonl").exists():
        raise FileExistsError("Choose a new output directory for a new live run")
    with httpx.Client(
        base_url="http://127.0.0.1:8000", timeout=90, trust_env=False
    ) as api:
        workspace = api.get("/api/v1/graphrag/context")
        workspace.raise_for_status()
        context = workspace.json()
        if not (
            context["provider"]["configured"] and context["provider"]["cloud_allowed"]
        ):
            raise RuntimeError("Gemini or cloud approval unavailable")
        baseline = preflight()
        if context["target_id"] != baseline["target"]:
            raise RuntimeError("API and inspected target differ")
        baseline["provider"] = context["provider"]
        (output / "ground-truth.json").write_text(
            json.dumps(baseline, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        with (output / "live.jsonl").open("x", encoding="utf-8") as stream:
            for case in [
                *SMOKE,
                *(key for key in baseline["cases"] if key not in SMOKE),
            ]:
                prepared = baseline["cases"][case]
                row = {"case_id": case, "phase": "smoke" if case in SMOKE else "full"}
                if prepared["context_classification"] == "UNSAFE_OR_UNREPRESENTABLE":
                    row["skipped"] = prepared["context_effect"]
                else:
                    start = time.perf_counter()
                    try:
                        result = api.post(
                            "/api/v1/graphrag/query", json=prepared["workspace_request"]
                        )
                        row.update(http_status=result.status_code, result=result.json())
                    except (httpx.HTTPError, ValueError) as exc:
                        row["error"] = type(exc).__name__
                    row["wall_ms"] = round((time.perf_counter() - start) * 1000)
                print(json.dumps(row, ensure_ascii=False), file=stream, flush=True)
                print(
                    case,
                    row.get("http_status"),
                    row.get("result", {}).get("status"),
                    flush=True,
                )
                if row.get("http_status") in {403, 503}:
                    detail = row["result"].get("detail")
                    if detail in {
                        "CLOUD_APPROVAL_REQUIRED",
                        "RUNTIME_UNAVAILABLE_OR_INCOMPATIBLE",
                        "GRAPH_BINDING_NOT_VERIFIED",
                        "GEMINI_NOT_CONFIGURED",
                    }:
                        break


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    run(parser.parse_args().output)
