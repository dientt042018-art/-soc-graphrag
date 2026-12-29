"""Opt-in disposable Neo4j integration tests. Never use a configured graph URI."""

import os
import subprocess
import time
from dataclasses import replace
from hashlib import sha256
from threading import Event
from types import SimpleNamespace
from uuid import uuid4

import pytest
from auth_test_support import PASSWORD, hashed, read_document, workspace_client
from neo4j import GraphDatabase
from neo4j.exceptions import ConstraintError, ServiceUnavailable
from test_kg_int01c import case, create, engine, store  # noqa: F401

from soc_graphrag.api.graphrag import runtime_factory, service_factory
from soc_graphrag.core.config import PROJECT_ROOT, Settings
from soc_graphrag.infrastructure.llm import StructuredResponse, TokenUsage
from soc_graphrag.main import create_app
from soc_graphrag.modules.graphrag.context import load_catalog
from soc_graphrag.modules.graphrag.workspace import workspace
from soc_graphrag.modules.knowledge_graph import runtime_sync_v21
from soc_graphrag.modules.knowledge_graph.synchronization import target


def docker(*args):
    return subprocess.check_output(["docker", *args], text=True, stderr=subprocess.PIPE).strip()


@pytest.fixture(scope="session")
def isolated_driver():
    if os.environ.get("SOC_TEST_ISOLATED_NEO4J") != "1":
        pytest.skip("Set SOC_TEST_ISOLATED_NEO4J=1 to start a disposable local container")
    name = "soc-graphrag-test-" + uuid4().hex
    container = docker(
        "run", "--detach", "--rm", "--pull=never", "--name", name,
        "--publish", "127.0.0.1::7687", "--env", "NEO4J_AUTH=none", "neo4j:5.26.34",
    )
    try:
        port = docker("port", container, "7687/tcp").rsplit(":", 1)[1]
        with GraphDatabase.driver(f"bolt://127.0.0.1:{port}", auth=None) as driver:
            for _ in range(90):
                try:
                    driver.verify_connectivity()
                    break
                except ServiceUnavailable:
                    time.sleep(1)
            else:
                pytest.fail("Disposable Neo4j did not start")
            ddl = (PROJECT_ROOT / "resources/graph_schema/v2.1.cypher").read_text(encoding="utf-8")
            with driver.session(database="neo4j") as session:
                for statement in ddl.split(";"):
                    if statement.strip():
                        session.run(statement.strip()).consume()
                session.run("CALL db.awaitIndexes(60)").consume()
            yield driver
    finally:
        docker("rm", "--force", container)


class Scripted:
    def __init__(self, requests):
        self.requests = requests

    def generate(self, *_args, **_kwargs):
        import json
        return StructuredResponse(json.dumps({"requests": self.requests}), TokenUsage())


@pytest.fixture
def isolated_workspace(isolated_driver, case, engine, monkeypatch, tmp_path, request):  # noqa: F811
    db, _, _, plan, dataset, raws, _, contexts, _ = case
    monkeypatch.setattr(target, "_lock_directory", lambda: tmp_path / "locks")
    driver = isolated_driver
    # This driver is created only by the disposable container fixture above.
    with driver.session(database="neo4j") as session:
        session.run("MATCH (n) DETACH DELETE n").consume()
    identity = target.Neo4jSyncTarget(driver, "neo4j").identity()
    sync = runtime_sync_v21.RuntimeSyncService(
        db, driver, identity.name, identity.id, engine,
        replay_plan=plan, replay_dataset=dataset,
    )
    first = store(db, contexts[0], raws[0], 101, engine)
    second = store(db, contexts[1], raws[1], 102, engine, mapping="linux_audit.user_auth")
    third = store(db, contexts[0], raws[0], 103, engine)
    extra = getattr(request, "param", 0)
    for index in range(extra):
        store(db, contexts[0], raws[0], 200 + index, engine)
    report = b'{"report_version":1,"event_source":"fixture","validation":{"findings":[]},"issues":[]}'
    with db.connect(immediate=True) as connection:
        connection.execute(
            "UPDATE normalized_events SET validation_report=?,validation_report_sha256=? "
            "WHERE event_id IN (?,?,?)",
            (report, sha256(report).hexdigest(), str(first), str(second), str(third)),
        )
    tid = uuid4()
    job = sync.create_job(tid, plan.environment_id, initialize_target=True).job.job_id
    assert sync.run_job(job, Event()).counts == {"PROJECTED": 3 + extra}
    catalog = load_catalog(db, target_id=tid, target_name=identity.name, plan=plan)
    runtime = SimpleNamespace(sync=sync, catalog=catalog)
    env = next(e for e in catalog.environments if e.id == plan.environment_id)
    source = next(s for s in env.sources if s.id == contexts[0].source_id)
    request = {
        "question": "List accepted SSH events", "mode": "QUERY",
        "environment_id": str(env.id), "source_ids": [str(source.id)],
        "scope": source.scopes[0], "cloud_approved": True,
    }
    app = create_app(Settings(graphrag_allow_cloud=True))
    app.dependency_overrides[runtime_factory] = lambda: lambda **_kw: _runtime(runtime)
    replies = [{"operation": "search", "event": "ssh_login_accepted"},
               {"operation": "traverse", "seed": 0, "role": "observed_account"}]
    app.dependency_overrides[service_factory] = lambda: (
        lambda rt: lambda req, **kw: workspace(rt, req, client=Scripted(replies), **kw)
    )
    api = workspace_client(app, db)
    yield driver, api, request, str(first), str(second), contexts, runtime


def _runtime(runtime):
    from contextlib import nullcontext
    return nullcontext(runtime)


def published(api, request):
    response = api.post("/api/v1/graphrag/query", json=request)
    response.raise_for_status()
    return response.json()


def test_scoped_workspace_and_tampered_paths(isolated_workspace):
    driver, api, request, first, second, _, _ = isolated_workspace
    baseline = published(api, request)
    assert first in str(baseline["evidence"])
    assert second not in str(baseline)
    with driver.session(database="neo4j") as session:
        # Corrupt only this disposable graph. A foreign edge must never be published.
        query = (
            "MATCH (a:Event {record_id:$a})-[r:HAS_ACCOUNT]->(n:Entity), "
            "(b:Event {record_id:$b}) "
            "CREATE (b)-[bad:HAS_ACCOUNT]->(n) SET bad=properties(r)"
        )
        # The schema rejects duplicate canonical relationship IDs.
        with pytest.raises(ConstraintError):
            session.run(query, a=first, b=second).consume()
        safe_query = query.replace("SET bad=properties(r)", "SET bad=r{.*,rel_id:$bad}")
        session.run(safe_query, a=first, b=second, bad="0" * 64).consume()
    result = published(api, request)
    assert second not in str(result)
    assert second not in str(result["graph"])
    assert second not in str(result["response"]["citations"])
    assert second not in str(result["stages"])


@pytest.mark.parametrize("mutation", [
    "cross_environment", "cross_source", "unauthorized_intermediate",
    "unauthorized_destination", "null_scope", "cross_host_identity",
])
def test_authority_on_each_published_path(isolated_workspace, mutation):
    driver, api, request, first, second, _, _ = isolated_workspace
    marker = "foreign-" + uuid4().hex
    with driver.session(database="neo4j") as session:
        if mutation == "null_scope":
            session.run(
                "MATCH (e:Event {record_id:$id}) "
                "SET e.host_scope=null,e.sensor_scope=null,e.account_observation_scope=null",
                id=first,
            ).consume()
        elif mutation in ("cross_environment", "cross_source", "unauthorized_intermediate"):
            if mutation == "cross_environment":
                session.run("MATCH (e:Event {record_id:$id}) SET e.environment_id=$env",
                            id=second, env=str(uuid4())).consume()
            # An unauthorized event attached to an otherwise authorized identity.
            session.run(
                "MATCH (a:Event {record_id:$a})-[r:HAS_ACCOUNT]->(n:Entity), "
                "(b:Event {record_id:$b}) "
                "CREATE (b)-[bad:HAS_ACCOUNT]->(n) SET bad=r{.*,rel_id:$rid}",
                a=first, b=second, rid="1" * 64,
            ).consume()
        else:
            # Same observed label with an unpermitted identity scope.
            session.run(
                "MATCH (e:Event {record_id:$b})-[r:HAS_ACCOUNT]->(n:Entity) "
                "CREATE (foreign:Entity) SET foreign=n{.*,entity_id:$eid,identity_scope:$scope} "
                "CREATE (e)-[bad:HAS_ACCOUNT]->(foreign) SET bad=r{.*,rel_id:$rid}",
                b=second, eid="2" * 64, scope=marker, marker=marker, rid="3" * 64,
            ).consume()
            if mutation == "unauthorized_destination":
                session.run(
                    "MATCH (a:Event {record_id:$a}),(n:Entity {entity_id:$eid}) "
                    "CREATE (a)-[r:HAS_ACCOUNT {rel_id:$rid}]->(n)",
                    a=first, eid="2" * 64, rid="4" * 64,
                ).consume()
    baseline = published(api, request)
    replies = [
        {"operation": "search", "event": "ssh_login_accepted"},
        {"operation": "traverse", "seed": 0, "role": "observed_account"},
        {"operation": "traverse", "seed": 1, "endpoint": "path_entity",
         "role": "observed_account", "event": "ssh_login_accepted"},
        {"operation": "inspect", "seed": 1, "endpoint": "path_entity"},
    ]
    api.app.dependency_overrides[service_factory] = lambda: (
        lambda rt: lambda req, **kw: workspace(rt, req, client=Scripted(replies), **kw)
    )
    for result in (baseline, published(api, request)):
        for surface in ("evidence", "graph", "response", "stages", "experiment"):
            assert second not in str(result[surface])
            assert marker not in str(result[surface])
            assert "2" * 64 not in str(result[surface])
        if mutation == "null_scope":
            assert first not in str(result["evidence"])


def test_archive_grant_rechecks_authority_and_limits(isolated_workspace, monkeypatch):
    from soc_graphrag.modules.graphrag import archive
    from soc_graphrag.modules.graphrag.graph_retrieval import storage

    _, api, request, first, _, _, runtime = isolated_workspace
    result = published(api, request)
    token = result["experiment"]["archive_grants"][first]
    endpoint = "/api/v1/graphrag/experimental/archive"
    payload = {"record_id": first, "token": token, "operation": "InspectEvidence"}
    response = api.post(endpoint, json=payload)
    assert response.status_code == 200, response.text
    from auth_test_support import with_session
    from fastapi.testclient import TestClient
    service = api.app.state.auth_service
    for username in ("other-user", "same-admin"):
        if username == "other-user":
            service.repo.create(username, hashed(), "soc_analyst", api.fixture_principal)
        other = with_session(TestClient(api.app, base_url=str(api.base_url), client=("127.0.0.1", 31001)),
                             service, "fixture-admin" if username == "same-admin" else username)
        assert other.post(endpoint, json=payload).status_code == 403
    assert api.post(endpoint, json={**payload, "token": token + "0"}).status_code == 403
    assert api.post(endpoint, json={**payload, "token": token + "é"}).status_code == 403
    assert api.post(endpoint, json={**payload, "record_id": str(uuid4())}).status_code == 403
    import json
    claim = json.loads(bytes.fromhex(token.split(".")[0]))
    with monkeypatch.context() as patch:
        patch.setattr(archive, "time", lambda: claim["expires"] + 1)
        assert api.post(endpoint, json=payload).status_code == 403
    with monkeypatch.context() as patch:
        patch.setattr(storage, "MAX_NORMALIZED_BYTES", 1)
        assert api.post(endpoint, json=payload).status_code == 403
    with monkeypatch.context() as patch:
        catalog = runtime.catalog
        environments = tuple(replace(env, sources=tuple(
            replace(source, scopes=()) if str(source.id) == claim["event"]["source_id"] else source
            for source in env.sources
        )) for env in catalog.environments)
        patch.setattr(runtime, "catalog", replace(catalog, environments=environments))
        assert api.post(endpoint, json=payload).status_code == 403


def test_revoked_query_cannot_publish_evidence_manifest(isolated_workspace):
    from concurrent.futures import ThreadPoolExecutor

    from fastapi.testclient import TestClient

    _, api, body, _, _, _, _ = isolated_workspace
    original = api.app.dependency_overrides[service_factory]()
    running, resume = Event(), Event()

    def blocked_factory(runtime):
        service = original(runtime)

        def delayed(*args, **kwargs):
            running.set()
            assert resume.wait(8)
            return service(*args, **kwargs)

        return delayed

    api.app.dependency_overrides[service_factory] = lambda: blocked_factory
    revoker = TestClient(api.app, base_url=str(api.base_url), client=("127.0.0.1", 31001))
    revoker.cookies.update(api.cookies)
    revoker.headers.update(api.headers)
    with ThreadPoolExecutor() as pool:
        pending = pool.submit(api.post, "/api/v1/graphrag/query", json=body)
        try:
            assert running.wait(8)
            assert revoker.post("/api/v1/auth/logout", json={}).status_code == 204
        finally:
            resume.set()
        result = pending.result()
    assert result.status_code == 401
    assert "evidence_response_id" not in result.json()
    with api.app.state.auth_service.repo.database.read_only() as db:
        assert db.execute("SELECT count(*) FROM workspace_evidence_manifest").fetchone() == (0,)


def test_deadline_preserves_independent_evidence(isolated_workspace, monkeypatch):
    from soc_graphrag.modules.graphrag.graph_retrieval import Retrieval

    _, api, request, first, _, _, _ = isolated_workspace
    original = Retrieval._execute

    def expire_after_read(self, op):
        result = original(self, op)
        self.deadline = 0
        self.driver.deadline = 0
        return result

    monkeypatch.setattr(Retrieval, "_execute", expire_after_read)
    result = published(api, request)
    assert result["status"] == "PARTIAL"
    assert first in str(result["evidence"])
    assert "DEADLINE" in str(result["stages"])


def test_read_budget_preserves_independent_evidence(isolated_workspace, monkeypatch):
    from soc_graphrag.modules.graphrag.graph_retrieval import Retrieval

    _, api, request, first, _, _, _ = isolated_workspace
    original = Retrieval._execute

    def exhaust_after_read(self, op):
        result = original(self, op)
        self.max_reads = sum(self.reads.values())
        return result

    monkeypatch.setattr(Retrieval, "_execute", exhaust_after_read)
    result = published(api, request)
    assert result["status"] == "PARTIAL"
    assert first in str(result["evidence"])
    assert "READ_BUDGET" in str(result["stages"])


def test_two_hop_rejects_foreign_intermediate(isolated_workspace):
    import json

    from soc_graphrag.modules.graphrag.graph_retrieval import (
        Authority,
        Retrieval,
        Traverse,
    )

    driver, api, request, first, second, _, runtime = isolated_workspace
    result = published(api, request)
    claim = json.loads(bytes.fromhex(result["experiment"]["archive_grants"][first].split(".")[0]))
    raw = claim["authority"]
    env = next(e for e in runtime.catalog.environments if str(e.id) == raw["environment"])
    source = next(s for s in env.sources if str(s.id) == raw["sources"][0])
    authority = Authority(**{**raw, "sources": tuple(raw["sources"]), "scopes": source.scopes})
    reader = Retrieval(runtime.sync, authority)
    op = Traverse(first, "out", "HAS_ACCOUNT", "HAS_ACCOUNT")
    before = reader.run(op)
    assert before.status == "COMPLETE"
    assert before.data["items"] and second not in str(before.data)
    with driver.session(database="neo4j") as session:
        session.run(
            "MATCH (a:Event {record_id:$a})-[r:HAS_ACCOUNT]->(n:Entity), "
            "(b:Event {record_id:$b}) CREATE (b)-[bad:HAS_ACCOUNT]->(n) "
            "SET bad=r{.*,rel_id:$rid}", a=first, b=second, rid="5" * 64,
        ).consume()
    after = reader.run(op)
    assert second not in str(after.data)
    assert "5" * 64 not in str(after.data)
    assert second not in str(published(api, request))


def test_cancellation_stops_coordinator(isolated_workspace, monkeypatch):
    from asyncio import CancelledError

    from soc_graphrag.modules.graphrag.graph_retrieval import Retrieval

    _, api, request, _, _, _, _ = isolated_workspace
    calls = []

    def cancel(self, op):
        calls.append(op)
        raise CancelledError()

    monkeypatch.setattr(Retrieval, "_execute", cancel)
    cancelled = api.post("/api/v1/graphrag/query", json=request)
    assert cancelled.status_code == 499 and cancelled.json() == {"detail": "REQUEST_CANCELLED"}
    assert len(calls) == 1


def test_cancellation_at_composed_endpoint_stops_remaining_branches(isolated_workspace, monkeypatch):
    from asyncio import CancelledError

    from soc_graphrag.modules.graphrag.graph_retrieval import Inspect, Retrieval

    _, api, request, _, _, _, _ = isolated_workspace
    replies = [
        {"operation": "search", "event": "ssh_login_accepted"},
        {"operation": "traverse", "seed": 0, "role": "observed_account"},
        {"operation": "inspect", "seed": 1, "endpoint": "path_event"},
        {"operation": "search", "event": "user_auth"},
    ]
    api.app.dependency_overrides[service_factory] = lambda: (
        lambda rt: lambda req, **kw: workspace(rt, req, client=Scripted(replies), **kw)
    )
    original = Retrieval._execute
    calls = []

    def cancel_at_endpoint(self, op):
        calls.append(op)
        if isinstance(op, Inspect):
            raise CancelledError()
        return original(self, op)

    monkeypatch.setattr(Retrieval, "_execute", cancel_at_endpoint)
    cancelled = api.post("/api/v1/graphrag/query", json=request)
    assert cancelled.status_code == 499 and cancelled.json() == {"detail": "REQUEST_CANCELLED"}
    assert isinstance(calls[-1], Inspect)
    assert sum(isinstance(op, Inspect) for op in calls) == 1


def test_explorer_induced_resolution(isolated_workspace, monkeypatch):
    from test_int09e_graph_explorer import make_client, post

    from soc_graphrag.modules.graphrag.graph_retrieval import graph

    driver, _, request, first, _, _, runtime = isolated_workspace
    target_id, env = runtime.catalog.target_id, request["environment_id"]

    def client(tid=target_id, environment=env):
        return make_client(lambda: graph.GraphQueryService(runtime.sync, tid, environment))

    api = client()
    data = post(api, "GetEvent", record_id=first)["data"]
    edge = next(r for r in data["relationships"] if r["type"] == "HAS_ACCOUNT")
    entity = edge["entity_id"]
    pin = data["events"][0]["props"]["projection_fingerprint"]
    refs = [{"record_id": first, "pin": pin}]
    op = "ResolveEvidence"
    ip = next(r["entity_id"] for r in data["relationships"] if r["type"] == "SOURCE_IP")
    direction = dict(template_id="ip_account", seed_id=ip)
    related = "RelatedEntities"
    assert post(api, related, **direction)["coverage"] == "EXACT_GROUPS"
    assert post(api, related, **direction, related_id=entity)["events"]
    for related_id in (None, entity):
        payload = dict(direction, related_id=related_id, filters={"end_ms": 0})
        result = post(api, related, **payload)
        assert result["reason"] == "EMPTY" and result["snapshot"] == "REQUEST_TRANSACTION"
        assert result["selection"]["filters"] == {"end_ms": 0}
        assert not post(client(environment=uuid4()), related, **payload)["complete"]
        assert not post(client(tid=uuid4()), related, **payload)["complete"]
    assert not post(api, op, records=refs)["entities"]
    assert not post(api, op, entity_ids=[entity])["events"]
    batch = dict(records=refs, entity_ids=[entity])
    result = post(api, op, **batch)
    assert result["complete"] and len(result["entities"]) == len(result["events"]) == 1
    assert {e["props"]["rel_id"] for e in result["relationships"]} == {
        r["props"]["rel_id"] for r in data["relationships"] if r["entity_id"] == entity
    }
    assert post(api, op, records=[{"record_id": first, "pin": "0"*64}])["reason"] == "STALE"
    for other in (client(environment=uuid4()), client(tid=uuid4())):
        failed = post(other, op, **batch)
        assert not failed["complete"] and first not in str(failed) and entity not in str(failed)
    with monkeypatch.context() as patch:
        patch.setattr(graph, "AGGREGATE_SCAN_LIMIT", 0)
        assert post(api, op, **batch)["reason"] == "BUDGET"
    with driver.session(database="neo4j") as session:
        session.run("MATCH (n:Entity {entity_id:$id}) SET n.identity_scope='outside'", id=entity).consume()
    for payload in (direction, dict(direction, related_id=entity), dict(template_id="account_ip", seed_id=entity)):
        denied = post(api, related, **payload)
        assert not denied["complete"] and "group_count" not in denied and not denied["events"]
    failed = post(api, op, **batch)
    assert failed["reason"] == "UNAVAILABLE" and not failed["events"] and not failed["entities"]


def test_explorer_shared_events(isolated_workspace):
    from test_int09e_graph_explorer import make_client, post

    from soc_graphrag.modules.graphrag.graph_retrieval.graph import GraphQueryService

    _, _, request, first, _, _, runtime = isolated_workspace
    api = make_client(lambda: GraphQueryService(runtime.sync, runtime.catalog.target_id, request["environment_id"]))
    data = post(api, "GetEvent", record_id=first)["data"]
    endpoints = {r["type"]: r["entity_id"] for r in data["relationships"]}
    other = next(role for role in endpoints if role != "HAS_ACCOUNT")
    args = dict(left=endpoints["HAS_ACCOUNT"], left_role="HAS_ACCOUNT", right=endpoints[other],
                right_role=other, filters={"source_event_type": "ssh_login_accepted"})
    page = post(api, "SharedEvents", **args, limit=1)
    assert page["next_offset"] == 1 and not page["complete"]
    tail = post(api, "SharedEvents", **args, limit=1, offset=1)
    assert tail["events"] and tail["events"] != page["events"]
    for part in (page, tail):
        assert {r["type"] for r in part["relationships"]} == {"HAS_ACCOUNT", other}
    args["left_role"] = "ACTOR_ACCOUNT"
    assert post(api, "SharedEvents", **args)["reason"] == "EMPTY"


@pytest.mark.parametrize("isolated_workspace", [28], indirect=True)
def test_ge04_hub(isolated_workspace):
    import json

    from soc_graphrag.modules.graphrag.graph_retrieval.graph import (
        EventFilter,
        GraphQueryLimit,
        GraphQueryService,
        base,
    )

    driver, _, req, first, _, _, rt = isolated_workspace
    reader = GraphQueryService(rt.sync, rt.catalog.target_id, req["environment_id"])
    with driver.session(database="neo4j") as session:
        seed, target_id, stamp = session.run(
            "MATCH (a:Entity)<-[:HAS_ACCOUNT]-(e:Event {record_id:$id})-[:SOURCE_IP]->(n:Entity) "
            "RETURN n.entity_id, a.entity_id, e.record_time_ms", id=first).single()
        # Degree ballast only, never a verified contributor. Outside the indexed window.
        session.run(
            "MATCH (n:Entity {entity_id:$seed}) UNWIND range(1,20000) AS i "
            "CREATE (e:Event {record_id:randomUUID(), environment_id:$env, class_uid:3002, "
            "record_time_ms:$stamp-i, source_event_type:'ssh_login_accepted', projection_version:$version, "
            "scope_status:'VERIFIED_REPLAY_SCOPE'})-[:SOURCE_IP {rel_id:randomUUID()}]->(n)",
            seed=seed, env=reader.environment_id, stamp=stamp, version=reader.params["projection"]).consume()
        assert session.run("MATCH (n:Entity {entity_id:$id}) RETURN COUNT { (n)--() }", id=seed).single()[0] > 20000

    filters = EventFilter(class_uid=3002, source_event_type="ssh_login_accepted", start_ms=stamp, end_ms=stamp)
    with pytest.raises(GraphQueryLimit):
        reader.related_entities(seed, "ip_account", EventFilter(), 10, 0)
    with pytest.raises(GraphQueryLimit):
        reader.related_entities(seed, "ip_account", EventFilter(start_ms=stamp-20000, end_ms=stamp), 10, 0)

    def walk(plan):
        yield plan
        for child in plan.get("children", []):
            yield from walk(child)

    normal = reader._rows
    plans = []

    def profile(tx, query, **params):
        result = tx.run("PROFILE " + query, **(reader.params | params))
        rows = [base.p._native(dict(row)) for row in result]
        operators = list(walk(result.consume().profile))
        if "USING INDEX" in query:
            assert len(rows) == 31
            assert any("IndexSeek" in x["operatorType"] and "record_time_ms" in str(x["args"])
                       for x in operators)
        plans.append((len(rows), sum(x.get("dbHits", 0) for x in operators),
                      [x["operatorType"].split("@")[0] for x in operators if "Index" in x["operatorType"]]))
        return rows

    def measure(label, fn):
        plans.clear()
        reader._rows = profile
        fn()
        reader._rows = normal
        start = time.perf_counter()
        result = fn()
        print(label, plans, round((time.perf_counter()-start)*1000, 1), len(json.dumps(result).encode()))
        return result

    before = measure("aggregate", lambda: reader.aggregate_events(
        filters=filters, entity_id=seed, role="SOURCE_IP", group_by="entity_id", group_role="HAS_ACCOUNT"))
    assert before["count"] == 30
    with pytest.raises(GraphQueryLimit):
        measure("degree", lambda: reader.shared_events(seed, target_id, "SOURCE_IP", "HAS_ACCOUNT",
                                                       EventFilter(start_ms=stamp, end_ms=stamp), 10, 0))
    print("degree rejection", plans)
    reader._rows = normal
    groups = measure("groups", lambda: reader.related_entities(seed, "ip_account", filters, 10, 0))
    assert groups["event_count"] == groups["groups"][0]["count"] == 30
    assert sum(hits for _, hits, _ in plans) < 10000
    ids = set()
    for offset in (0, 10, 20):
        page = measure("page", lambda: reader.related_entities(seed, "ip_account", filters, 10, offset, target_id))
        assert len(page["events"]) == 10
        ids.update(row["props"]["record_id"] for row in page["events"])
    assert len(ids) == 30
    from test_int09e_graph_explorer import make_client, post

    client = make_client(lambda: reader)
    window = {"start_ms": stamp, "end_ms": stamp, "source_event_type": "ssh_login_accepted"}
    for operation, params in (
        ("SharedEvents", dict(left=seed, right=target_id, left_role="SOURCE_IP",
                              right_role="HAS_ACCOUNT", filters=window)),
        ("RelatedEntities", dict(seed_id=seed, template_id="ip_account")),
        ("RelatedEntities", dict(seed_id=seed, template_id="ip_account", filters=window)),
        ("RelatedEntities", dict(seed_id=seed, template_id="ip_account", filters=window, related_id=target_id)),
    ):
        start = time.perf_counter()
        raw = client.post("/api/explorer", json=dict(operation=operation, limit=10, **params))
        print(operation, raw.json()["reason"], len(raw.content), round((time.perf_counter()-start)*1000, 1))
        if operation == "SharedEvents" or "filters" not in params:
            assert raw.json()["reason"] == "BUDGET" and "event_count" not in raw.json()
        else:
            assert raw.json()["reason"] in ("FOUND", "MORE")
    window = dict(source_event_type="ssh_login_accepted", from_ms=stamp, to_exclusive_ms=stamp+2,
                  bucket_ms=1, limit=10)
    hist = measure("histogram", lambda: reader.timeline(**window))
    assert hist["counts"] == [30, 0] and hist["unknown_time"] == "NOT_CHECKED"
    page = measure("timeline page", lambda: reader.timeline(**window, bucket=0))
    assert page["next_offset"] == 10 and not page["complete"]
    timeline_ids = []
    for offset in (0, 10, 20):
        part = post(client, "Timeline", **window, bucket=0, offset=offset)
        timeline_ids.extend(e["props"]["record_id"] for e in part["events"])
    assert timeline_ids == sorted(ids)
    for bucket in (None, 0):
        http = client.post("/api/explorer", json=dict(operation="Timeline", **window, bucket=bucket))
        print("timeline HTTP", bucket, len(http.content))
        assert http.json()["snapshot"] == "REQUEST_TRANSACTION"
    assert post(client, "Timeline", **window, bucket=1)["reason"] == "EMPTY"
    broad = dict(window, from_ms=stamp-20000, bucket_ms=20002)
    assert post(client, "Timeline", **broad)["reason"] == "BUDGET"
    for field, value in [("scope", "outside"), ("source_id", str(uuid4()))]:
        assert post(client, "Timeline", **window, **{field: value})["reason"] == "UNAVAILABLE"
    # Re-read after an unauthorized change in the isolated database.
    with driver.session(database="neo4j") as session:
        session.run("MATCH (e:Event {record_id:$id}) SET e.projection_fingerprint=$bad",
                    id=first, bad="0"*64).consume()
    response = post(client, "RelatedEntities", template_id="ip_account", seed_id=seed,
                    filters={"start_ms": stamp, "end_ms": stamp, "source_event_type": "ssh_login_accepted"})
    assert response["reason"] == "UNAVAILABLE" and "event_count" not in response
    assert post(client, "Timeline", **window)["reason"] == "UNAVAILABLE"


def test_timeline_freshness_and_ack(isolated_workspace):
    from test_int09e_graph_explorer import make_client, post

    from soc_graphrag.modules.graphrag.graph_retrieval.graph import GraphQueryService

    driver, _, req, first, _, _, rt = isolated_workspace
    client = make_client(lambda: GraphQueryService(rt.sync, rt.catalog.target_id, req["environment_id"]))
    event = post(client, "GetEvent", record_id=first)["data"]["events"][0]["props"]
    time_ms = event["record_time_ms"]
    args = dict(source_event_type="ssh_login_accepted", source_id=event["source_id"],
                from_ms=time_ms, to_exclusive_ms=time_ms+1, bucket_ms=1)
    before = post(client, "Timeline", **args)
    assert before["counts"] == [2]
    with driver.session(database="neo4j") as session:
        session.run("MATCH (e:Event {record_id:$id}) DETACH DELETE e", id=first).consume()
    after = post(client, "Timeline", **args, bucket=0)
    assert after["total"] == 1 and after["snapshot"] == "REQUEST_TRANSACTION"
    assert before["policy_sha256"] == after["policy_sha256"]
    with rt.sync.state.database.connect(immediate=True) as conn:
        conn.execute("DELETE FROM graph_projection_state WHERE event_id=?",
                     (after["events"][0]["props"]["record_id"],))
    assert post(client, "Timeline", **args)["reason"] == "UNAVAILABLE"


def test_investigation_real_round_trip(isolated_workspace, tmp_path):
    from test_int09e_graph_explorer import make_client, post
    from test_investigation_graph import api, mutation, new

    from soc_graphrag.infrastructure.migrations import apply_migrations
    from soc_graphrag.infrastructure.sqlite import SQLiteDatabase
    from soc_graphrag.modules.graphrag.graph_retrieval.graph import GraphQueryService
    from soc_graphrag.modules.investigation_graph.repository import Repository

    driver, _, request, first, _, _, runtime = isolated_workspace
    def reader():
        return GraphQueryService(runtime.sync, runtime.catalog.target_id, request["environment_id"])

    db = SQLiteDatabase(tmp_path / "investigations.db")
    with db.connect(immediate=True) as conn:
        apply_migrations(conn)
    repo = Repository(db, runtime.catalog.target_id, request["environment_id"])
    data = post(make_client(reader), "GetEvent", record_id=first)["data"]
    source = dict(id=first, kind="event", pin=data["events"][0]["props"]["projection_fingerprint"])
    edge = data["relationships"][0]
    target_id = edge["entity_id"]
    link = dict(id=edge["props"]["rel_id"], source=first, target=target_id)
    with api(repo, reader) as client:
        path = new(client)
        assert client.patch(path, json=mutation(1, nodes=[dict(source,pin="0"*64)])).status_code == 422
        body = mutation(1, nodes=[source, dict(id=target_id,kind="entity")], links=[link])
        assert client.patch(path, json=body).json() == {"revision":2}
    with api(repo, reader) as client:
        resolved = client.get(path+"/resolve").json()
        assert resolved["coverage"] == {"resolved":2}
        assert resolved["events"][0]["props"]["projection_fingerprint"] == source["pin"]
        assert [r["props"]["rel_id"] for r in resolved["relationships"]] == [link["id"]]
        with driver.session(database="neo4j") as session:
            session.run("MATCH (e:Event {record_id:$id}) DETACH DELETE e", id=first).consume()
        partial = client.get(path+"/resolve").json()
        assert partial["coverage"] == {"resolved":1,"unavailable":1}
        assert not partial["events"] and not partial["relationships"]
        assert client.patch(path, json=mutation(2,title="Keep unavailable")).status_code == 200
        assert first in read_document(repo, path.rsplit("/",1)[1], client.fixture_principal)["document"]["nodes"]


def test_workspace_evidence_import_origin(isolated_workspace):
    from test_investigation_graph import api, mutation, new

    from soc_graphrag.modules.graphrag.graph_retrieval.graph import GraphQueryService
    from soc_graphrag.modules.investigation_graph.repository import Repository

    driver, workspace_api, request, _, _, _, runtime = isolated_workspace
    assert workspace_api.post("/api/v1/graphrag/query",
                              json=request | {"expected_target_id":str(uuid4())}).status_code == 409
    result = published(workspace_api, request)
    response = result["evidence_response_id"]
    assert result["metrics"]["llm_calls"] == 1
    events = [ref for ref in result["importable_evidence"] if ref["kind"] == "events"]
    assert len(events) >= 2
    wider = published(workspace_api, request | {"scope":None})
    paths = [ref for ref in wider["importable_evidence"] if ref["kind"] == "relationships"]
    assert paths
    repo = Repository(runtime.sync.state.database, runtime.catalog.target_id, request["environment_id"])

    def reader():
        return GraphQueryService(runtime.sync, runtime.catalog.target_id, request["environment_id"])

    admin_auth = workspace_api.app.state.auth_service
    admin_auth.repo.create("other-user", hashed(), "soc_analyst", workspace_api.fixture_principal)
    with api(repo, reader, username="other-user") as other_user:
        own = new(other_user)
        assert other_user.post(own+"/import", json={"response_id":response,"evidence":[events[0]]}).status_code == 422
    with api(repo, reader, credentials_from=workspace_api) as client:
        graph = new(client)
        request_import = {"response_id": response, "evidence": [events[0]]}
        rejected = [
            dict(request_import, response_id=str(uuid4())),
            dict(request_import, evidence=[dict(events[0], key=str(uuid4()))]),
            dict(request_import, evidence=[dict(events[0], kind="aggregations")]),
            dict(request_import, origin={"authority": "local"}),
            dict(request_import, evidence=[events[0]] * 9),
        ]
        for item in rejected:
            assert client.post(graph+"/import", json=item).status_code == 422
        reply = client.post(graph+"/import", json=request_import)
        assert reply.status_code == 200, reply.text
        batch = reply.json()
        event = batch["events"][0]["props"]
        ref = dict(id=event["record_id"], pin=event["projection_fingerprint"], kind="event")
        assert client.get(graph+"/resolve").json()["events"] == []
        assert client.patch(graph, json=mutation(1, nodes=[ref])).status_code == 422
        with api(repo, reader) as later_session:
            assert later_session.patch(graph, json=mutation(1, nodes=[ref], imports=[batch["import_id"]])).status_code == 422
        update = mutation(1, nodes=[ref], imports=[batch["import_id"]])
        assert client.patch(graph, json=update).json() == {"revision":2}
        assert client.patch(graph, json=update).json() == {"revision":2}
        other = new(client)
        path_import = client.post(other+"/import", json={"response_id":wider["evidence_response_id"],"evidence":[paths[0]]})
        assert path_import.status_code == 200, path_import.text
        traversal = path_import.json()
        assert len(traversal["events"]) == len(traversal["entities"]) == len(traversal["relationships"]) == 1
        assert client.patch(other, json=mutation(1, imports=[traversal["import_id"]], nodes=[ref])).status_code == 422
        from soc_graphrag.modules.investigation_graph.service import index_batch
        path_nodes, path_links = index_batch(traversal)
        full = [dict(id=key,kind=kind,pin=pin) for key,(kind,pin) in path_nodes.items()]
        assert client.patch(other, json=mutation(1, imports=[traversal["import_id"]],
                                                 nodes=full, links=list(path_links.values()))).status_code == 200
        assert client.get(other+"/resolve").json()["relationships"] == traversal["relationships"]

    with repo.database.connect(immediate=True) as conn:
        conn.execute("UPDATE workspace_evidence_manifest SET expires_ms=0")
    with api(repo, reader) as client:
        assert client.post(graph+"/import", json=request_import).status_code == 422
        reopened = client.get(graph+"/resolve").json()
        assert reopened["workspace_nodes"] == [ref["id"]]
        assert reopened["events"][0]["props"]["projection_fingerprint"] == ref["pin"]
        with repo.database.connect(immediate=True) as conn:
            conn.execute("UPDATE data_sources SET status='DISABLED' WHERE source_id=?", (event["source_id"],))
        blocked = client.get(graph+"/resolve").json()
        assert not blocked["events"] and blocked["pending"][0]["id"] == ref["id"]
        assert client.patch(graph, json=mutation(2, title="Keep Workspace reference")).status_code == 200
        doc = read_document(repo, graph.rsplit("/",1)[-1], client.fixture_principal)["document"]
        assert len(doc["workspace_origins"]) == 1
        assert ref["id"] in doc["nodes"]


def _serve_restarted_fixture(kind, port, database_path, bolt_url, database_id, plan, dataset,
                             target_id, environment):
    from uvicorn import Config, Server

    from soc_graphrag.api.graph_explorer import create_app as explorer_app
    from soc_graphrag.infrastructure.sqlite import SQLiteDatabase
    from soc_graphrag.modules.auth.repository import AuthRepository
    from soc_graphrag.modules.auth.service import AuthService
    from soc_graphrag.modules.graphrag.graph_retrieval.graph import GraphQueryService
    from soc_graphrag.modules.investigation_graph.repository import Repository
    from soc_graphrag.modules.investigation_graph.service import InvestigationService
    from soc_graphrag.modules.knowledge_graph.mapping_v21 import GraphMappingEngine

    database = SQLiteDatabase(database_path)
    settings = Settings(_env_file=None, graphrag_allow_cloud=False)
    with GraphDatabase.driver(bolt_url, auth=None) as driver:
        engine = GraphMappingEngine(PROJECT_ROOT / "resources/graph_mappings",
                                    PROJECT_ROOT / "resources/ocsf/ocsf-1.7.0.compiled.json")
        sync = runtime_sync_v21.RuntimeSyncService(
            database, driver, "neo4j", database_id, engine, replay_plan=plan, replay_dataset=dataset)

        def reader():
            return GraphQueryService(sync, target_id, environment)

        if kind == "explorer":
            repo = Repository(database, target_id, environment)
            app = explorer_app(reader, port=port, investigations=InvestigationService(repo, reader), settings=settings)
        else:
            app = create_app(settings)
            catalog = load_catalog(database, target_id=target_id, target_name="neo4j", plan=plan)
            app.dependency_overrides[runtime_factory] = lambda: lambda **_kw: _runtime(
                SimpleNamespace(sync=sync, catalog=catalog))
            app.state.auth_service = AuthService(AuthRepository(database), settings)
            app.state.infrastructure = SimpleNamespace(sqlite=database)

        Server(Config(app, host="127.0.0.1", port=port, proxy_headers=False, log_level="warning",
                      lifespan="off")).run()


def test_ge07_built_browser(isolated_workspace, monkeypatch, case):  # noqa: F811
    import re
    import socket
    from contextlib import ExitStack, contextmanager
    from multiprocessing import get_context
    from threading import Thread

    from uvicorn import Config, Server

    from soc_graphrag.api import graphrag
    from soc_graphrag.api.graph_explorer import create_app as explorer_app
    from soc_graphrag.modules.graphrag.graph_retrieval.graph import GraphQueryService
    from soc_graphrag.modules.investigation_graph.repository import Repository
    from soc_graphrag.modules.investigation_graph.service import InvestigationService

    browser_mode = os.environ.get("SOC_GE07_BROWSER")
    if browser_mode not in {"1", "users"}:
        pytest.skip("Opt-in Chrome acceptance against the existing frontend build")
    driver, workspace_api, request, _, _, _, runtime = isolated_workspace
    def reader():
        return GraphQueryService(runtime.sync, runtime.catalog.target_id, request["environment_id"])

    account_service = workspace_api.app.state.auth_service
    for username in ("analyst-a", "analyst-b"):
        account_service.repo.create(username, hashed(), "soc_analyst", workspace_api.fixture_principal)
    monkeypatch.setattr(graphrag, "LLMSettings", lambda: SimpleNamespace(
        llm_provider="scripted", llm_model="fixture",
        deepseek_api_key=SimpleNamespace(get_secret_value=lambda: "fixture"),
    ))
    def explorer():
        store = Repository(runtime.sync.state.database, runtime.catalog.target_id, request["environment_id"])
        return explorer_app(reader, port=8019, investigations=InvestigationService(store, reader))

    @contextmanager
    def serve(app, port):
        server = Server(Config(app, host="127.0.0.1", port=port, proxy_headers=False, log_level="warning", lifespan="off"))
        thread = Thread(target=server.run, daemon=True)
        thread.start()
        try:
            for _ in range(100):
                if server.started:
                    break
                time.sleep(0.05)
            assert server.started
            yield
        finally:
            server.should_exit = True
            thread.join(timeout=10)

    @contextmanager
    def restart_process(kind, port):
        _, _, _, plan, dataset, *_ = case
        process = get_context("spawn").Process(target=_serve_restarted_fixture, args=(
            kind, port, runtime.sync.state.database.path, f"bolt://{driver.address}",
            runtime.sync.target.database_id, plan, dataset, runtime.catalog.target_id, request["environment_id"]))
        process.start()
        try:
            for _ in range(120):
                assert process.is_alive()
                try:
                    with socket.create_connection(("127.0.0.1", port), timeout=0.1):
                        break
                except OSError:
                    time.sleep(0.1)
            else:
                pytest.fail(f"Restarted {kind} process did not bind its fixture port")
            yield process.pid
        finally:
            if process.is_alive():
                process.terminate()
            process.join(timeout=10)
            process.close()

    frontend = PROJECT_ROOT / "frontend"
    # The fixture uses its own port and API targets while the local Workspace stays online.
    preview = subprocess.Popen(["node", str(frontend / "node_modules/vite/bin/vite.js"), "preview",
                                "--port", "4207", "--strictPort", "--bypass-lock"],
                               cwd=frontend, env=os.environ | {"SOC_EXPLORER_PORT":"8019", "SOC_API_PORT":"8018"},
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    def run_browser(phase, *args):
        output = subprocess.run(["node", "scripts/ge07_browser.mjs", "4207", phase, *args], cwd=PROJECT_ROOT,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, encoding="utf-8", timeout=100,
                                env=os.environ | {"SOC_AUTH_TEST_PASSWORD": PASSWORD})
        print(output.stdout.encode("ascii", errors="backslashreplace").decode("ascii"))
        assert output.returncode == 0
        return output.stdout

    try:
        for _ in range(80):
            if preview.poll() is not None:
                pytest.fail(f"Vite preview exited before readiness: {preview.communicate()[0]}")
            try:
                with socket.create_connection(("127.0.0.1", 4207), timeout=0.1):
                    break
            except OSError:
                time.sleep(0.1)
        else:
            pytest.fail("Vite preview did not listen on port 4207")
        with ExitStack() as stack:
            stack.enter_context(serve(workspace_api.app,8018))
            stack.enter_context(serve(explorer(),8019))
            run_browser("users")
            if browser_mode == "users":
                return
            saved = run_browser("save")
            graph_id = re.search(r"BROWSER SAVED ([0-9a-f-]+)", saved)[1]
            run_browser("late", graph_id)
        with ExitStack() as stack:
            first_pid = stack.enter_context(restart_process("workspace",8018))
            second_pid = stack.enter_context(restart_process("explorer",8019))
            assert first_pid != second_pid
            run_browser("restart", graph_id)
    finally:
        preview.terminate()
        preview.wait(timeout=10)
