from types import SimpleNamespace
from uuid import uuid4

import pytest
from auth_test_support import workspace_client
from fastapi import FastAPI
from test_int09c_evidence_retrieval import case as case
from test_int09c_evidence_retrieval import engine as engine
from test_int09c_evidence_retrieval import graph as graph
from test_int09c_evidence_retrieval import setup as setup
from test_int09c_evidence_retrieval import valid_report as valid_report
from test_source_registry_service import database as database
from test_source_registry_service import registry as registry

from soc_graphrag.api.auth import install_auth
from soc_graphrag.api.source_registry import router
from soc_graphrag.modules.source_registry.errors import AuthorizationRejected
from soc_graphrag.modules.source_registry.repository import SourceRepository
from soc_graphrag.modules.source_registry.service import SourceRegistryService


def client_for(database, *, peer="127.0.0.1"):
    app = FastAPI()
    app.include_router(router)
    app.state.infrastructure = SimpleNamespace(sqlite=database)
    install_auth(app, lambda request: request.app.state.auth_service)
    return workspace_client(app, database, peer=peer)


def registration(client, **overrides):
    return {
        "name": "Fixture collector",
        "producer_hint": "openssh",
        "source_type_hint": "authentication",
        "client_id": str(client.client_id),
        "external_source_id": "collector-test",
        **overrides,
    }


def test_register_and_read_summary_and_binding(database, registry):
    env, client, _, _ = registry
    http = client_for(database)
    path = f"/api/v1/environments/{env.environment_id}"
    result = http.post(f"{path}/sources", json=registration(client))
    assert result.status_code == 201
    source = result.json()
    assert source["status"] == "ACTIVE"
    assert source["environment_id"] == str(env.environment_id)
    assert source["producer_hint"] == "openssh"
    assert source in http.get(f"{path}/sources").json()
    assert client.client_id.hex in http.get(f"{path}/clients").text.replace("-", "")
    detail = f"/api/v1/sources/{source['source_id']}"
    assert http.get(detail).json() == source
    [binding] = http.get(f"{detail}/bindings").json()
    assert set(binding) == {
        "binding_id", "environment_id", "source_id", "client_id", "external_source_id",
        "status", "created_at", "updated_at",
    }
    assert binding["client_id"] == str(client.client_id)
    assert binding["source_id"] == source["source_id"]
    assert binding["external_source_id"] == "collector-test"
    with SourceRepository.transaction(database) as repo:
        assert repo.get_source(source["source_id"]).source_config == {}


def test_duplicate_binding_rolls_back_source_and_is_client_scoped(database, registry):
    env, client, source, binding = registry
    http = client_for(database)
    path = f"/api/v1/environments/{env.environment_id}/sources"
    body = registration(client, external_source_id=binding.external_source_id)
    assert http.post(path, json=body).status_code == 409
    assert [row["source_id"] for row in http.get(path).json()] == [str(source.source_id)]
    with SourceRepository.transaction(database, write=True) as repo:
        other = repo.create_client(environment_id=env.environment_id, client_type="relay", name="Other")
    assert http.post(path, json=body | {"client_id": str(other.client_id)}).status_code == 201


@pytest.mark.parametrize(
    ("condition", "status"),
    [("environment", 409), ("client", 409), ("foreign", 422), ("missing", 404)],
)
def test_register_validates_environment_and_client(database, registry, condition, status):
    env, client, _, _ = registry
    with SourceRepository.transaction(database, write=True) as repo:
        if condition == "environment":
            repo.disable_environment(env.environment_id)
        elif condition == "client":
            repo.disable_client(client.client_id)
        elif condition == "foreign":
            other = repo.create_environment(name="Outside")
            client = repo.create_client(environment_id=other.environment_id, name="Outside", client_type="relay")
    body = registration(client)
    if condition == "missing":
        body["client_id"] = str(uuid4())
    http = client_for(database)
    path = f"/api/v1/environments/{env.environment_id}/sources"
    assert http.post(path, json=body).status_code == status
    assert len(http.get(path).json()) == 1


def test_rename_preserves_config_bytes_hints_and_binding(database, registry):
    _, _, source, _ = registry
    http = client_for(database)
    path = f"/api/v1/sources/{source.source_id}"

    def raw_config():
        with database.read_only() as db:
            return db.execute("SELECT source_config_json FROM data_sources").fetchone()[0]

    snapshot = raw_config()
    before = http.get(path).json()
    bindings = http.get(f"{path}/bindings").json()
    edited = http.patch(path, json={"name": "New display name"}).json()
    assert edited["name"] == "New display name"
    assert {k: v for k, v in edited.items() if k not in {"name", "updated_at"}} == {
        k: v for k, v in before.items() if k not in {"name", "updated_at"}
    }
    assert raw_config() == snapshot
    assert http.get(f"{path}/bindings").json() == bindings
    rejected = http.patch(path, json={"name": "Overwritten", "source_config": {"value": "fixture-secret"}})
    assert rejected.status_code == 422 and "fixture-secret" not in rejected.text
    assert http.get(path).json() == edited


def test_disable_rejects_ingestion_preserving_binding(database, registry):
    _, client, source, binding = registry
    service = SourceRegistryService(database)
    key = service.issue_credential(client.client_id).api_key
    assert service.authorize_ingestion(key, binding.external_source_id).source_id == source.source_id
    http = client_for(database)
    path = f"/api/v1/sources/{source.source_id}"
    disabled = http.post(f"{path}/disable", json={})
    assert disabled.status_code == 200 and disabled.json()["status"] == "DISABLED"
    assert http.post(f"{path}/disable", json={}).json() == disabled.json()
    assert http.get(f"{path}/bindings").json()[0]["status"] == "ACTIVE"
    with pytest.raises(AuthorizationRejected):
        service.authorize_ingestion(key, binding.external_source_id)


@pytest.mark.parametrize(
    ("peer", "headers", "status"),
    [
        ("192.0.2.8", {}, 403),
        ("127.0.0.1", {"Host": "outside.example"}, 403),
        ("127.0.0.1", {"Origin": "http://outside.example"}, 403),
        ("127.0.0.1", {"Origin": "http://127.0.0.1:5173"}, 403),
        ("127.0.0.1", {"Sec-Fetch-Site": "cross-site"}, 403),
        ("127.0.0.1", {"Content-Type": "text/plain"}, 415),
    ],
)
def test_write_requires_local_same_origin_json(database, registry, peer, headers, status):
    env, client, _, _ = registry
    path = f"/api/v1/environments/{env.environment_id}/sources"
    assert client_for(database, peer=peer).post(path, json=registration(client), headers=headers).status_code == status
    assert len(client_for(database).get(path).json()) == 1


def test_same_origin_and_bad_inputs(database, registry):
    env, client, _, _ = registry
    http = client_for(database)
    path = f"/api/v1/environments/{env.environment_id}/sources"
    headers = {"Host": "127.0.0.1:5173", "Origin": "http://127.0.0.1:5173", "Sec-Fetch-Site": "same-origin"}
    service = SourceRegistryService(database)
    key = service.issue_credential(client.client_id).api_key.get_secret_value()
    for overrides in ({"name": key}, {"external_source_id": "x" * 129}, {"source_config": {"approval": "fake"}}):
        rejected = http.post(path, json=registration(client, **overrides), headers=headers)
        assert rejected.status_code == 422 and key not in rejected.text
    assert http.post(path, json=registration(client), headers=headers).status_code == 201
    assert http.get(f"/api/v1/sources/{uuid4()}/bindings").status_code == 404


def test_disable_preserves_existing_archive_normalized_and_graph(graph):
    reader, driver, database = graph[:3]
    source_id = reader.events()["items"][0]["props"]["source_id"]

    def snapshot():
        with database.read_only() as db:
            return {
                table: db.execute(f"SELECT * FROM {table} ORDER BY rowid").fetchall()
                for table in ("raw_records", "normalized_events", "graph_projection_state")
            }

    before = snapshot()
    nodes, edges = repr(driver.nodes), repr(driver.edges)
    assert all(before.values())
    assert client_for(database).post(f"/api/v1/sources/{source_id}/disable", json={}).status_code == 200
    assert snapshot() == before and (repr(driver.nodes), repr(driver.edges)) == (nodes, edges)
    assert reader.events()["items"]
