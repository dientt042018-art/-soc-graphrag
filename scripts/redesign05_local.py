"""Exercise the public experimental Workspace path with fixed model outputs."""
import json
from functools import partial as bind
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from fastapi.testclient import TestClient
from soc_graphrag.core.config import Settings
from soc_graphrag.infrastructure.llm import (
    ErrorCode,
    LLMError,
    StructuredResponse,
    TokenUsage,
)
from soc_graphrag.main import create_app
from soc_graphrag.modules.graphrag.graph_retrieval import Retrieval

ROOT = Path("data")
CASES = {row["case_id"]: row for row in json.loads(
    (ROOT / "simp01b/adjudication.json").read_text(encoding="utf-8-sig"))}


class FixedClient:
    def __init__(self, *replies):
        self.replies = iter(replies)

    def generate(self, _system, _text, _schema):
        reply = next(self.replies)
        if isinstance(reply, LLMError):
            raise reply
        return StructuredResponse(json.dumps({"requests": reply}), TokenUsage())


def run(api, case, arm, *replies, overrides=None):
    request = {**CASES[case]["workspace_request"], "experimental": arm, **(overrides or {})}
    from soc_graphrag.api.graphrag import service_factory
    from soc_graphrag.modules.graphrag.workspace import workspace

    app.dependency_overrides[service_factory] = lambda: (
        lambda runtime: bind(workspace, runtime, client=FixedClient(*replies))
    )
    try:
        if arm == "initial":
            request.pop("experimental")
        result = api.post("/api/v1/graphrag/query", json=request)
    finally:
        app.dependency_overrides.pop(service_factory, None)
    result.raise_for_status()
    doc = result.json()
    refs = [row["reference"] for row in doc["evidence"]]
    assert all(item["reference"] in refs for item in doc["response"]["citations"])
    return doc


app = create_app(Settings(graphrag_allow_cloud=True))
app.state.infrastructure = SimpleNamespace(sqlite=None)
with TestClient(app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 31000)) as api:
    alert = [{"operation": "search", "event": "alert", "ip": "172.19.131.174"}]
    first = run(api, "U20", "initial", alert)
    second = run(api, "U20", "supplementary", alert, [
        {"operation": "correlate", "seed": 0, "rule": "alert_flow"},
    ])
    matches = {(row["data"]["seed_id"], row["data"]["match_id"]) for row in second["evidence"]
               if row["reference"]["kind"] == "correlations"}
    oracle = json.loads((ROOT / "simp01b/canonical-cross-check.json").read_text(encoding="utf-8-sig"))
    assert matches == {tuple(pair[:2]) for pair in oracle["U20"]["pairs"]}
    assert first["metrics"]["llm_calls"] == 1 and second["metrics"]["llm_calls"] == 2
    count = run(api, "U30", "initial", [{"operation": "aggregate", "event": "user_acct", "status": 1}])
    assert count["response"]["coverage"][0]["exact_count"] == 7
    partial = run(api, "U16", "initial", [{"operation": "search", "event": "http_request"},
                                          {"operation": "correlate", "seed": 1, "rule": "alert_flow"}])
    assert partial["status"] == "PARTIAL" and len(partial["evidence"]) == 41
    identity = run(api, "U40", "initial", [{"operation": "entities", "entity": "Account", "value": "jhall"},
                                         {"operation": "traverse", "seed": 0, "role": "observed_account",
                                          "event": "ssh_login_accepted"}])
    assert len({row["data"]["props"]["record_id"] for row in identity["evidence"]
                if row["reference"]["kind"] == "events"
                and row["data"]["props"]["source_event_type"] == "ssh_login_accepted"}) == 6
    path = run(api, "U23", "initial", [
        {"operation": "search", "event": "ssh_login_accepted", "account": "jhall"},
        {"operation": "traverse", "seed": 0, "role": "observed_account"},
    ])
    assert len(path["graph"]["relationships"]) == 3
    assert len(path["graph"]["entities"]) == 1 and len(path["stages"]) == 2
    assert all(edge["props"]["rel_id"] in {
        entry["reference"]["key"] for entry in path["evidence"]
        if entry["reference"]["kind"] == "relationships"
    } for edge in path["graph"]["relationships"])
    refused = api.post("/api/v1/graphrag/query", json={
        **CASES["U30"]["workspace_request"], "experimental": "initial", "cloud_approved": False,
    })
    assert refused.status_code == 403
    failure = run(api, "U20", "supplementary", alert, LLMError(ErrorCode.API_FAILURE))
    assert failure["evidence"] == first["evidence"]
    assert failure["experiment"]["follow_up_error"] == "API_FAILURE"
    wrong_source = api.post("/api/v1/graphrag/query", json={
        **CASES["U30"]["workspace_request"], "experimental": "initial",
        "source_ids": ["12345678-1234-4567-8123-123456789abc"],
    })
    assert wrong_source.status_code == 403
    grants = path["experiment"]["archive_grants"]
    record, token = next(iter(grants.items()))
    endpoint = "/api/v1/graphrag/experimental/archive"
    payload = {"record_id": record, "token": token, "operation": "InspectEvidence"}
    archive = api.post(endpoint, json=payload)
    archive.raise_for_status()
    assert archive.json()["data"]["normalized"]
    raw = api.post(endpoint, json={**payload, "raw_ordinal": 0})
    raw.raise_for_status()
    assert raw.json()["data"]["raw"]
    tampered = api.post(endpoint, json={**payload, "token": token + "0"})
    wrong_id = api.post(endpoint, json={**payload, "record_id": next(key for key in grants if key != record)})
    assert tampered.status_code == wrong_id.status_code == 403
    from soc_graphrag.modules.graphrag.archive import grant

    encoded = token.split(".")[0]
    claim = json.loads(bytes.fromhex(encoded))
    outside_time = grant({**claim["authority"], "start_ms": 0, "end_ms": 0}, claim["event"])
    wrong_digest = grant(claim["authority"], {**claim["event"], "payload_sha256": "0" * 64})
    wrong_scope = grant({**claim["authority"], "scopes": []}, claim["event"])
    for denied_token in (outside_time, wrong_digest, wrong_scope):
        assert api.post(endpoint, json={**payload, "token": denied_token}).status_code == 403
    with patch("soc_graphrag.modules.graphrag.archive.time", return_value=claim["expires"] + 1):
        assert api.post(endpoint, json=payload).status_code == 403
    blocked = api.post(endpoint, json=payload, headers={"origin": "https://example.org"})
    assert blocked.status_code == 403
    (ROOT / "redesign05b-archive-checks.json").write_text(json.dumps({
        "normalized": archive.status_code, "raw": raw.status_code, "tampered": tampered.status_code,
        "wrong_record": wrong_id.status_code, "outside_time": 403, "expired": 403, "wrong_digest": 403, "missing_scope": 403, "cross_origin": blocked.status_code,
    }), encoding="utf-8")
    with patch("soc_graphrag.modules.graphrag.service.Retrieval",
               side_effect=lambda sync, auth: Retrieval(sync, auth, max_reads=1)):
        limited = run(api, "U30", "initial", [{"operation": "aggregate", "event": "user_acct", "status": 1}])
    assert limited["status"] == "PARTIAL"
    assert not limited["evidence"] and not limited["experiment"]["archive_grants"]
    with patch("soc_graphrag.modules.graphrag.service.Retrieval",
               side_effect=lambda sync, auth: Retrieval(sync, auth, seconds=0)):
        expired = run(api, "U30", "initial", [{"operation": "aggregate", "event": "user_acct", "status": 1}])
    assert expired["status"] == "PARTIAL" and not expired["evidence"]
    for document in (path, first, second, count, partial, identity, failure, limited, expired):
        document["experiment"].pop("archive_grants", None)
    window_denied = run(api, "U23", "initial", [
        {"operation": "search", "event": "ssh_login_accepted", "account": "jhall"},
        {"operation": "traverse", "seed": 0, "role": "observed_account"},
    ], overrides={"time": {"start_ms": 0, "end_ms": 0}})
    assert not window_denied["evidence"] and not window_denied["response"]["citations"]
    assert not any(window_denied["graph"].values())
    assert all(not step.get("diagnostics") or record not in str(step["diagnostics"])
               for stage in window_denied["stages"] for step in stage["steps"])
    foreign = api.post("/api/v1/graphrag/query", json={
        **CASES["U23"]["workspace_request"],
        "environment_id": "12345678-1234-4567-8123-123456789abc",
    })
    assert foreign.status_code == 422
    exact ={"outside_time": window_denied, "foreign_environment": foreign.status_code, "budget": limited, "deadline": expired, "U23": path, "U20_A": first, "U20_B": second, "U30": count, "U16": partial, "U40": identity,
             "cloud_denied": refused.status_code, "source_denied": wrong_source.status_code, "follow_up_failure": failure}
    (ROOT / "redesign05-local.json").write_text(json.dumps(exact, ensure_ascii=False), encoding="utf-8")
    print("Workspace checks passed on Neo4j with fixed responses.")
