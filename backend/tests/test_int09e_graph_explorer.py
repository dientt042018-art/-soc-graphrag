import base64
from hashlib import sha256
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
import test_int09c_evidence_retrieval as bundle_fixtures
from fastapi.testclient import TestClient

from soc_graphrag.api.graph_explorer import create_app
from soc_graphrag.infrastructure.migrations import apply_migrations
from soc_graphrag.infrastructure.sqlite import SQLiteDatabase
from soc_graphrag.modules.evidence_access.graph import GraphQueryService
from soc_graphrag.modules.evidence_access.retrieval import (
    EvidenceBundle,
    RetrievalStatus,
)
from soc_graphrag.modules.source_registry.models import SourceMetadata
from soc_graphrag.modules.source_registry.repository import SourceRepository

case = bundle_fixtures.case
engine = bundle_fixtures.engine
graph = bundle_fixtures.graph
setup = bundle_fixtures.setup
valid_report = bundle_fixtures.valid_report

ORIGIN = "http://127.0.0.1:8010"


def make_client(factory, *, client_ip="127.0.0.1"):
    return TestClient(create_app(factory, port=8010), base_url=ORIGIN, client=(client_ip, 30000))


def post(client, operation, **payload):
    response = client.post("/api/explorer", json={"operation": operation, **payload})
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    return response.json()


@pytest.mark.parametrize("payload", [
    {"operation": "DELETE"},
    {"operation": "FindEvents", "limit": 51},
    {"operation": "FindEvents", "limit": True},
    {"operation": "GetSubgraph", "entity_ids": ["f" * 64, "f" * 64]},
    {"operation": "GetSubgraph", "record_ids": ["fa5bc5c3-56f8-53be-9994-a86355068927"] * 51},
    {"operation": "FindEvents", "offset": -1},
    {"operation": "FindEvents", "filters": {"observed_ip": "192.0.2.1"}},
    {"operation": "FindEvents", "filters": {"start_ms": 20, "end_ms": 10}},
    {"operation": "FindEvents", "database": "other"},
    {"operation": "FindEvents", "filters": {"environment_id": "ignored"}},
    {"operation": "FindEvents", "target_id": "ignored"},
    {"operation": "FindEntities", "entity_type": "Other"},
    {"operation": "GetEvent", "record_id": str(uuid4())},
    {"operation": "ExpandEntity", "entity_id": "f" * 64, "role": "UNSUPPORTED"},
    {"operation": "InspectEvidence", "record_id": "fa5bc5c3-56f8-53be-9994-a86355068927", "raw_ordinal": 32},
])
def test_validation_does_not_allocate_reader(payload):
    def forbidden():
        pytest.fail("Unexpected reader")

    response = make_client(forbidden).post("/api/explorer", json=payload)
    assert response.status_code == 422
    assert response.json() == {"detail": "Invalid Explorer operation or parameters"}


@pytest.mark.parametrize(("ip", "headers"), [
    ("192.0.2.1", {}),
    ("127.0.0.1", {"host": "example.test"}),
    ("127.0.0.1", {"origin": "https://example.test"}),
    ("127.0.0.1", {"sec-fetch-site": "cross-site"}),
])
def test_local_boundary(ip, headers):
    assert make_client(None, client_ip=ip).get("/explorer/", headers=headers).status_code == 403


def test_local_static_assets_and_media_type():
    client = make_client(None)
    page = client.get("/explorer/", headers={"origin": ORIGIN})
    assert page.status_code == 200 and "Graph Explorer" in page.text
    assert "frame-ancestors 'none'" in page.headers["content-security-policy"]
    assert client.get("/explorer/vendor/cytoscape-3.33.1.min.js").status_code == 200
    assert client.post("/api/explorer", data={"operation": "FindEvents"}).status_code == 415


def test_context_uses_runtime_environment_and_existing_boundary(tmp_path):
    database = SQLiteDatabase(tmp_path / "context.sqlite3")
    with database.connect(immediate=True) as connection:
        apply_migrations(connection)
        registry = SourceRepository(connection)
        environment = registry.create_environment(name="Allowed")
        other = registry.create_environment(name="Other")
        source = registry.create_source(
            environment_id=environment.environment_id, metadata=SourceMetadata(name="Selected")
        )
        registry.create_source(
            environment_id=other.environment_id, metadata=SourceMetadata(name="Excluded")
        )
    checks = []
    reader = SimpleNamespace(
        environment_id=str(environment.environment_id),
        target_id=str(uuid4()),
        service=SimpleNamespace(state=SimpleNamespace(database=database), replay_plan=None),
        events=lambda *, limit: checks.append(limit),
    )
    client = make_client(lambda: reader)
    assert client.get("/api/explorer/context", headers={"origin": "https://example.test"}).status_code == 403
    assert checks == []
    response = client.get("/api/explorer/context")
    assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
    assert checks == [1]
    body = response.json()
    assert body["environment_id"] == reader.environment_id
    assert body["target_id"] == reader.target_id
    assert body["sources"] == [{"source_id": str(source.source_id), "name": "Selected"}]
    assert body["scopes"] == []
    assert "ssh_login_accepted" in body["event_types"]


def test_context_storage_failure_is_sanitized():
    def unavailable():
        raise OSError("private configuration")

    response = make_client(unavailable).get("/api/explorer/context")
    assert response.status_code == 503
    assert response.json() == {"detail": "Explorer context unavailable"}


def test_get_subgraph_returns_display_contract_and_partial_metadata():
    environment_id, target_id = str(uuid4()), str(uuid4())
    seed = "f" * 64

    def visualize(*, filters, record_ids, entity_ids):
        assert filters.source_event_type == "alert"
        assert record_ids == [] and entity_ids == [seed]
        return {
            "events": [], "entities": [], "relationships": [],
            "total": {"nodes": 1200, "relationships": 3600}, "complete": False,
        }

    client = make_client(lambda: SimpleNamespace(
        environment_id=environment_id, target_id=target_id, visualization=visualize,
    ))
    result = post(client, "GetSubgraph", filters={"source_event_type": "alert"}, entity_ids=[seed])
    assert result["version"] == "graph-visualization-1.0.0"
    assert result["context"] == {"environment_id": environment_id, "target_id": target_id}
    assert result["complete"] is False and result["total"]["nodes"] == 1200
    assert not {"raw", "normalized", "provenance"} & result.keys()


def test_unexpected_failure_does_not_log_evidence(caplog):
    def failed_reader():
        raise RuntimeError("test-only private payload")

    response = make_client(failed_reader).post("/api/explorer", json={"operation": "FindEvents"})
    assert response.status_code == 500
    assert response.json() == {"detail": "Explorer request failed"}
    assert "RuntimeError" in caplog.text and "test-only private payload" not in caplog.text


@pytest.mark.parametrize("status", list(RetrievalStatus))
def test_status_and_per_request_reader(monkeypatch, status):
    from soc_graphrag.api import graph_explorer

    allocated = []

    def factory():
        reader = object()
        allocated.append(reader)
        return reader

    class Service:
        def __init__(self, reader):
            assert reader is allocated[-1]

        def retrieve(self, request):
            assert request.limit == 20
            return EvidenceBundle("evidence-bundle-1.0.0", status, "FindEvents", {},
                                  {}, {}, {"pin": "preserved"}, {"reason": "UNCHANGED"})

    monkeypatch.setattr(graph_explorer.evidence, "EvidenceRetrievalService", Service)
    client = make_client(factory)
    for _ in range(2):
        body = post(client, "FindEvents")
        assert body["status"] == status and body["provenance"] == {"pin": "preserved"}
    assert len(allocated) == 2 and allocated[0] is not allocated[1]


def test_fixture_graph_archive_and_scope(graph):
    template, driver, db, account_id, scoped, _ordinary, _ = graph
    before = (db.path.read_bytes(), len(driver.nodes), len(driver.edges))

    def reader():
        return GraphQueryService(template.service, template.target_id, template.environment_id)

    client = make_client(reader)
    rid = min(scoped)
    first = post(client, "FindEvents", filters={"class_uid": 3002}, limit=1)
    assert first["status"] == "PARTIAL" and first["metadata"]["next_offset"] == 1
    second = post(client, "FindEvents", filters={"class_uid": 3002}, limit=1, offset=1)
    assert first["data"]["events"] != second["data"]["events"]
    detail = post(client, "GetEvent", record_id=rid)
    assert detail["status"] == "FOUND"
    assert {x["props"]["rel_id"] for x in detail["data"]["relationships"]} == {
        x["props"]["rel_id"] for x in driver.edges if x["record_id"] == rid
    }
    assert not post(client, "ExpandEntity", entity_id=account_id)["data"]["relationships"]
    summary = post(client, "InspectEvidence", record_id=rid)
    assert summary["data"]["traceability"]["status"] == "VERIFIED"
    assert summary["data"]["raw"] is None
    raw = post(client, "InspectEvidence", record_id=rid, raw_ordinal=0)
    original = base64.b64decode(raw["data"]["raw"]["payload"], validate=True)
    assert sha256(original).hexdigest() == raw["data"]["traceability"]["raw_references"][0]["payload_sha256"]
    assert post(client, "InspectEvidence", record_id=rid, raw_ordinal=1)["status"] == "UNAVAILABLE"
    outsider = make_client(lambda: GraphQueryService(template.service, UUID(template.target_id), uuid4()))
    assert post(outsider, "GetEvent", record_id=rid)["status"] == "UNAVAILABLE"
    assert (db.path.read_bytes(), len(driver.nodes), len(driver.edges)) == before
