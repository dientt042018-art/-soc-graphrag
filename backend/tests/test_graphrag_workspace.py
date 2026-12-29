"""Workspace boundary and coordinator tests with a scripted provider."""

import json
from types import SimpleNamespace
from uuid import uuid4

import pytest
from auth_test_support import workspace_client

from soc_graphrag.api.graphrag import runtime_factory, service_factory
from soc_graphrag.core.config import Settings
from soc_graphrag.infrastructure.llm import (
    StructuredResponse,
    TokenUsage,
)
from soc_graphrag.infrastructure.sqlite import SQLiteDatabase
from soc_graphrag.main import create_app
from soc_graphrag.modules.graphrag.context import (
    ContextCatalog,
    EnvironmentChoice,
    SourceChoice,
)
from soc_graphrag.modules.graphrag.graph_retrieval import Aggregate, Authority, Result
from soc_graphrag.modules.graphrag.graph_retrieval.graph import EventFilter
from soc_graphrag.modules.graphrag.response_generation import Branch, project
from soc_graphrag.modules.graphrag.response_generation.generation import (
    answer_from_evidence,
)
from soc_graphrag.modules.graphrag.workspace import workspace


@pytest.fixture
def boundary(tmp_path):
    env, source, target = uuid4(), uuid4(), uuid4()
    catalog = ContextCatalog(target, "test", (
        EnvironmentChoice(env, "lab", (SourceChoice(source, "ssh", scopes=("scope",)),)),
    ))
    runtime = SimpleNamespace(catalog=catalog)
    app = create_app(Settings(graphrag_allow_cloud=True))
    from contextlib import nullcontext
    app.dependency_overrides[runtime_factory] = lambda: lambda **_: nullcontext(runtime)
    calls = []

    class Reader:
        def __init__(self, _sync, authority):
            self.authority = authority
            self.results = []
            self.calls = 128
            self.max_reads = 4000
            self.reads = {"neo4j": 0, "sqlite": 0}

        def remaining_seconds(self):
            return 30

        def run(self, op):
            assert isinstance(op, Aggregate)
            result = Result(op, "COMPLETE", {"count": 0, "groups": [], "complete": True}, self.authority)
            self.results.append(result)
            return result

    runtime.sync = None
    class Client:
        def generate(self, system, payload, schema):
            calls.append(json.loads(payload))
            return StructuredResponse('{"requests":[{"operation":"aggregate","event":"ssh_login_accepted"}]}',
                                      TokenUsage())

    app.dependency_overrides[service_factory] = lambda: (
        lambda rt: lambda req, **kw: workspace(rt, req, client=Client(), **kw)
    )
    from unittest.mock import patch
    with patch("soc_graphrag.modules.graphrag.service.Retrieval", Reader):
        api = workspace_client(app, SQLiteDatabase(tmp_path / "auth.db"))
        yield api, {"question": "count SSH", "mode": "QUERY", "environment_id": str(env),
                        "source_ids": [str(source)], "scope": "scope", "cloud_approved": True,
                        "time": {"start_ms": 100, "end_ms": 200}}, calls


def test_workspace_exact_zero_and_trusted_time(boundary):
    api, body, calls = boundary
    response = api.post("/api/v1/graphrag/query", json=body)
    assert response.status_code == 200
    doc = response.json()
    assert doc["status"] == "COMPLETE"
    assert doc["response"]["objective_results"][0]["facts"][0]["count"] == 0
    assert calls[0]["trusted_time"] == [100, 200]
    assert doc["metrics"]["llm_calls"] == 1
    assert not doc["graph"]["events"]


@pytest.mark.parametrize("change", ["cloud", "source", "scope", "origin"])
def test_workspace_rejects_before_provider(boundary, change):
    api, body, calls = boundary
    headers = {}
    if change == "cloud":
        body = {**body, "cloud_approved": False}
    elif change == "source":
        body = {**body, "source_ids": [str(uuid4())]}
    elif change == "scope":
        body = {**body, "scope": "foreign"}
    else:
        headers = {"origin": "https://example.org"}
    assert api.post("/api/v1/graphrag/query", json=body, headers=headers).status_code == 403
    assert not calls


@pytest.mark.parametrize(("state", "exists", "exact"), [
    ("COMPLETE", True, 3),
    ("EMPTY", False, 0),
    ("PARTIAL", None, None),
])
def test_workspace_preserves_existence_truth_value(monkeypatch, state, exists, exact):
    authority = Authority("target", "env", ("source",), ("scope",), 0, 100)
    data = {"count": exact, "groups": [], "complete": state != "PARTIAL"}
    if exists is not None:
        data["exists"] = exists
    result = Result(Aggregate(EventFilter(), exists=True), state, data, authority)
    projection = project((Branch(state, (result,)),), authority)
    monkeypatch.setattr("soc_graphrag.modules.graphrag.workspace.run", lambda *_args, **_kw: {
        "context": None, "projection": projection, "metrics": {}, "operations": [],
        "initial_operations": 1, "follow_up_error": None,
    })
    response = workspace(None, SimpleNamespace(mode="QUERY"), client=object())["response"]
    coverage = response["coverage"][0]
    assert coverage["exists"] is exists
    assert coverage["exact_count"] == exact
    assert coverage["status"] == state
    if exists is None:
        assert "Không có" not in response["answer"]
        assert not response["citations"]
    else:
        assert ("Có bản ghi" if exists else "Không có bản ghi") in response["answer"]
        assert "[E1]" in response["answer"]


def test_workspace_group_truncation_preserves_exact_total(monkeypatch):
    authority = Authority("target", "env", ("source",), ("scope",), 0, 100)
    groups = [{"value": "alert", "count": 2}]
    op = Aggregate(EventFilter(), group_by="source_event_type")
    result = Result(op, "COMPLETE", {"count": 5, "groups": groups, "groups_truncated": True,
                                     "complete": True}, authority)
    projection = project((Branch("COMPLETE", (result,)),), authority)
    monkeypatch.setattr("soc_graphrag.modules.graphrag.workspace.run", lambda *_args, **_kw: {
        "context": None, "projection": projection, "metrics": {}, "operations": [],
        "initial_operations": 1, "follow_up_error": None,
    })
    response = workspace(None, SimpleNamespace(mode="QUERY"), client=object())["response"]
    assert response["coverage"][0]["exact_count"] == 5
    assert response["coverage"][0]["groups"] == groups
    assert response["coverage"][0]["groups_truncated"]
    assert "Danh sách nhóm thống kê chưa đầy đủ" in response["answer"]


def test_empty_branch_does_not_establish_absence_for_unfinished_branch():
    empty = {"status": "EMPTY", "outputs": [{"status": "EMPTY", "complete": True}]}
    deferred = {"status": "INCOMPLETE_DEPENDENCY", "outputs": []}
    projection = {"sections": [empty], "citations": {}}
    assert "Không có kết quả phù hợp" in answer_from_evidence(projection, [])
    projection["sections"].append(deferred)
    assert "Không có kết quả phù hợp" not in answer_from_evidence(projection, [])
