from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from uuid import uuid4

import pytest
from auth_test_support import prepare, read_document, with_session
from fastapi.testclient import TestClient

from soc_graphrag.api.graph_explorer import create_app
from soc_graphrag.infrastructure.migrations import MIGRATIONS_DIR, apply_migrations
from soc_graphrag.infrastructure.sqlite import SQLiteDatabase
from soc_graphrag.modules.investigation_graph.repository import Repository
from soc_graphrag.modules.investigation_graph.service import InvestigationService


@pytest.fixture
def workspace(tmp_path):
    database = SQLiteDatabase(tmp_path / "workspace.db")
    older = tmp_path / "migrations"
    older.mkdir()
    for migration in sorted(MIGRATIONS_DIR.glob("*.sql"))[:10]:
        (older / migration.name).write_bytes(migration.read_bytes())
    with database.connect(immediate=True) as conn:
        apply_migrations(conn, older)
        counts = {table: conn.execute(f"SELECT count(*) FROM {table}").fetchone()
                  for table in ("data_sources", "normalized_events", "graph_projection_state")}
        assert apply_migrations(conn) == (11, 12, 13)
        for table, count in counts.items():
            assert conn.execute(f"SELECT count(*) FROM {table}").fetchone() == count
    return Repository(database, uuid4(), uuid4())


def api(repository, reader=None, *, credentials_from=None, username="fixture-admin"):
    def unavailable():
        raise RuntimeError()
    app = create_app(unavailable, port=8010,
                     investigations=InvestigationService(repository, reader or unavailable))
    service = prepare(repository.database)
    client = TestClient(app, base_url="http://127.0.0.1:8010", client=("127.0.0.1", 10001))
    if credentials_from is None:
        return with_session(client, service, username)
    client.cookies.update(credentials_from.cookies)
    client.headers.update({"origin": str(client.base_url), "x-csrf-token": credentials_from.headers["x-csrf-token"]})
    client.fixture_principal = credentials_from.fixture_principal
    return client


def new(client):
    identity = str(uuid4())
    for _ in range(2):
        assert client.post("/api/explorer/investigations", json=dict(id=identity, title="Draft")).status_code == 200
    return f"/api/explorer/investigations/{identity}"


def mutation(revision, **fields):
    return dict(expected_revision=revision, mutation_id=str(uuid4()), **fields)


def test_revision_and_restart(workspace):
    with api(workspace) as client:
        path = new(client)
        assert len(client.get("/api/explorer/investigations").json()) == 1
        assert client.patch(path, json=mutation(1, owner="foreign")).status_code == 422
        assert client.patch(path, json=mutation(1, view={"zoom": 0})).status_code == 422
        assert client.post("/api/explorer/investigations", json={"id":str(uuid4()), "title":"a"*121}).status_code == 422
        with ThreadPoolExecutor(max_workers=2) as pool:
            payloads = [mutation(1, title=title) for title in ("First", "Second")]
            results = list(pool.map(lambda body: client.patch(path, json=body), payloads))
        assert sorted(r.status_code for r in results) == [200, 409]
        winner = payloads[next(i for i,r in enumerate(results) if r.status_code == 200)]
    with api(workspace) as client:
        assert client.patch(path, json=winner).json() == {"revision": 2}
        assert client.patch(path, json={**winner, "title":"Other"}).status_code == 409
        assert client.get(path).json()["title"] == winner["title"]
        assert client.post(path+"/delete", json={"expected_revision":1}).status_code == 409
        other = new(client)
        assert client.post(path+"/delete", json={"expected_revision":2}).status_code == 200
        assert client.get(other).status_code == 200
        assert client.get(path).status_code == 404
    with workspace.database.read_only() as conn:
        assert conn.execute("SELECT count(*) FROM investigation_mutation").fetchone() == (0,)


def test_partial_load_and_transaction_rollback(workspace):
    keys = ["a"*64, "b"*64, "c"*64]
    entities = [{"labels":["Entity"], "props":{"entity_id":key}} for key in keys]
    notes = [dict(id=str(uuid4()), subject=key, text="Private note") for key in keys]
    reader = SimpleNamespace(
        resolve_evidence=lambda *args: dict(relationships=[]),
        hydrate_investigation=lambda *args: dict(events=[], entities=entities[:1], relationships=[],
            statuses=dict(zip(keys, ["resolved", "unavailable", "unchecked"], strict=True))))
    with api(workspace, lambda: reader) as client:
        path = new(client)
        assert client.patch(path, json=mutation(1, nodes=[dict(id=k,kind="entity") for k in keys], notes=notes)).json() == {"revision":2}
        loaded = client.get(path+"/resolve").json()
        assert loaded["coverage"] == {"resolved":1,"unavailable":1,"unchecked":1}
        assert len(loaded["notes"]) == 1
        assert client.patch(path, json=mutation(2, nodes=[dict(id=keys[0],kind="entity",position={"x":10,"y":20})])).status_code == 200
        assert client.patch(path, json=mutation(3, nodes=[dict(id=keys[0],kind="entity")]*2)).status_code == 422
        assert client.patch(path, json=mutation(3, nodes=[dict(id=keys[0],kind="entity",position={"x":1e99,"y":0})])).status_code == 422
        with workspace.database.connect(immediate=True) as conn:
            conn.execute("CREATE TRIGGER reject_receipt BEFORE INSERT ON investigation_mutation "
                         "BEGIN SELECT RAISE(ABORT,'fixture'); END")
        assert client.patch(path, json=mutation(3,title="Rollback")).status_code == 503
        with workspace.database.connect(immediate=True) as conn:
            conn.execute("DROP TRIGGER reject_receipt")
        assert client.get(path).json()["title"] == "Draft"
        doc = read_document(workspace, path.rsplit("/",1)[1], client.fixture_principal)
        assert doc["revision"] == 3
        assert set(doc["document"]["nodes"]) == set(keys)
        assert len(doc["document"]["notes"]) == 3
    with api(workspace) as client:
        loaded = client.get(path+"/resolve").json()
        assert loaded["coverage"] == {"unchecked":3} and loaded["notes"] == []
        assert client.patch(path, json=mutation(3,title="Offline")).status_code == 200
    other = Repository(workspace.database, uuid4(), workspace.context[2])
    assert api(other).get(path).status_code == 404


def test_near_render_limit_and_measurement(workspace):
    from time import perf_counter

    keys = [f"{i:064x}" for i in range(1000)]
    reader = SimpleNamespace(
        resolve_evidence=lambda *args: dict(relationships=[]),
        hydrate_investigation=lambda *args: dict(events=[], entities=[], relationships=[],
            statuses=dict.fromkeys(keys, "unchecked")))
    with api(workspace, lambda: reader) as client:
        path = new(client)
        nodes = [dict(id=k, kind="entity", position={"x":i,"y":-i}) for i,k in enumerate(keys)]
        for name, request in [
            ("add_refs", lambda: client.patch(path, json=mutation(1,nodes=nodes))),
            ("layout", lambda: client.patch(path, json=mutation(2,nodes=nodes,view={"zoom":2}))),
            ("list", lambda: client.get("/api/explorer/investigations")),
            ("get", lambda: client.get(path)),
            ("resolve_mock_budget", lambda: client.get(path+"/resolve")),
        ]:
            start = perf_counter()
            result = request()
            print(name, round((perf_counter()-start)*1000, 1), len(result.request.content), len(result.content))
            assert result.status_code == 200
        assert result.json()["coverage"] == {"unchecked":1000}
        assert client.patch(path, json=mutation(3,nodes=[dict(id="f"*64,kind="entity")])).status_code == 422
