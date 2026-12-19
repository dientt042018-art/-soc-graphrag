"""Actual A/B/C code; synthetic handoffs and transactional in-memory driver double."""

import json
from copy import deepcopy
from pathlib import Path

import pytest
from test_fix06b_mapping_v21 import AUDIT, DIGEST, DNS, ENV, FLOW, HTTP, SSH, item
from test_fix06c_resolution_v21 import modify_identity

from soc_graphrag.modules.knowledge_graph import mapping_v21 as m
from soc_graphrag.modules.knowledge_graph import projection_v21 as p
from soc_graphrag.modules.knowledge_graph import resolution_v21 as r
from soc_graphrag.modules.knowledge_graph import schema_v21 as s

ROOT = Path(__file__).resolve().parents[2]
DATA = {"user": {"name": "jhall"}, "src_endpoint": {"ip": "192.0.2.1", "port": 42},
        "unmapped": {"openssh_observed_hostname": "mail"}}


@pytest.fixture(scope="module")
def engine():
    return m.GraphMappingEngine(ROOT / "resources/graph_mappings", ROOT / "resources/ocsf/ocsf-1.7.0.compiled.json")


def target(**overrides):
    return p.IsolatedReplayTarget(**(dict(database="neo4j", database_id="test-db", environment_id=str(ENV),
                                        provenance_sha256=DIGEST, allow_isolated_replay=True) | overrides))


def checked(engine, mapping=SSH, **kwargs):
    result = item(engine, mapping, **kwargs)
    for proof in result.scope.evidence:
        proof.binding_id = ENV
        proof.client_id = ENV
    return result


def build(engine, *items):
    return p.build_snapshot(items, engine, target())


def test_metadata_and_decisions(engine):
    i = checked(engine, payload=DATA)
    before = deepcopy(i)
    plan = build(engine, i)
    assert i == before
    assert len(plan.events) == 1 and len(plan.entities) == len(plan.relationships) == 3
    props = plan.events[0]["props"]
    assert props["projection_version"] == p.PROJECTION_VERSION
    assert len(props["normalized_lineage_sha256"]) == len(props["projection_fingerprint"]) == 64
    obs = json.loads(props["observations_json"])
    assert len(obs) == 3
    assert {o["identity_status"] for o in obs} == {"RESOLVED_OBSERVED_LABEL"}
    assert {o["extraction_status"] for o in obs} == {"PENDING_RESOLUTION"}
    assert {o["rel_id"] for o in obs} == {e["props"]["rel_id"] for e in plan.relationships}
    assert props["raw_reference_pins"] == engine.map(i).event_properties["raw_reference_pins"]


def test_shared_account_cross_source(engine):
    a = checked(engine, payload=DATA)
    b = modify_identity(checked(engine, AUDIT, payload=DATA), event_suffix="audit")
    plan = build(engine, a, b)
    assert len(plan.events) == 2 and len(plan.entities) == 3 and len(plan.relationships) == 5
    assert build(engine, b, a) == plan


def test_dns_repeat_and_fallback(engine):
    i = checked(engine, DNS, activity=2, payload={"query": {"hostname": "_bad.example"}, "answers": [
        {"type": "A", "rdata": "192.0.2.1", "ttl": 10}, {"type": "A", "rdata": "192.0.2.1", "ttl": 20}]})
    plan = build(engine, i)
    assert len(plan.entities) == 1 and len(plan.relationships) == 2
    obs = json.loads(plan.events[0]["props"]["observations_json"])
    fallback = next(x for x in obs if x["role"] == "QUERIES_DOMAIN")
    assert fallback["identity_status"] == "FALLBACK_ONLY" and "rel_id" not in fallback
    assert sum(x["identity_status"] == "CONTEXT_ONLY" for x in obs) == 2
    assert {x["props"]["ttl"] for x in plan.relationships} == {10, 20}


def test_isolated_event_retained(engine):
    plan = build(engine, checked(engine, HTTP, payload={"src_endpoint": {"ip": "127.0.0.1"}}))
    assert len(plan.events) == 1 and not plan.entities and not plan.relationships


@pytest.mark.parametrize("overrides", [{"allow_isolated_replay": False}, {"database": "system"},
                                       {"provenance_sha256": "invalid"}])
def test_target_guard(overrides):
    with pytest.raises(s.SchemaV21Error):
        target(**overrides)


@pytest.mark.parametrize("status", ["MISSING_SCOPE", "REJECTED_SCOPE"])
def test_unverified_target_rejected(engine, status):
    with pytest.raises(s.SchemaV21Error):
        build(engine, checked(engine, status=status))


def test_target_provenance_mismatch(engine):
    with pytest.raises(s.SchemaV21Error):
        p.build_snapshot([checked(engine)], engine, target(provenance_sha256="b" * 64))


def test_duplicate_events_rejected(engine):
    i = checked(engine)
    with pytest.raises(s.SchemaV21Error, match="duplicate Event"):
        build(engine, i, i)


def test_empty_snapshot_rejected(engine):
    with pytest.raises(s.SchemaV21Error, match="empty snapshot"):
        build(engine)


def test_lineage_evidence_changes_fingerprint(engine):
    i = checked(engine, payload=DATA)
    a = build(engine, i)
    i.scope.evidence[0].source_snapshot_sha256 = "b" * 64
    b = build(engine, i)
    assert a.fingerprint != b.fingerprint
    assert a.entities == b.entities and a.relationships == b.relationships
    assert a.events[0]["props"]["normalized_lineage_sha256"] != b.events[0]["props"]["normalized_lineage_sha256"]


def test_flow_uint64(engine):
    plan = build(engine, checked(engine, FLOW, payload={"unmapped": {"suricata_flow_id": "18446744073709551615"}}))
    assert plan.events[0]["props"]["native_flow_id"] == "18446744073709551615"


def test_bad_payload_rejected_before_session(engine):
    i = checked(engine)
    i.handoff.event.payload_json += " "
    with pytest.raises(m.GraphMappingError):
        p.project_snapshot(None, [i], engine, target())


def test_preview_is_not_writable(engine):
    preview = r.ScopedIdentityResolver(engine, policy=r.ObservationPolicy.DS02_OBSERVED_LABEL).resolve(checked(engine))
    assert not preview.writable
    with pytest.raises(AttributeError):
        p.project_snapshot(None, [preview], engine, target())


class Result:
    def __init__(self, rows=()):
        self.rows = list(rows)

    def __iter__(self):
        return iter(deepcopy(self.rows))

    def data(self):
        return deepcopy(self.rows)

    def consume(self):
        return None


class Driver:
    """Test double, not a Cypher interpreter or real Neo4j server."""
    def __init__(self):
        self.nodes, self.edges = [], []
        self.identity = {"id": "test-db", "name": "neo4j"}
        self.catalog_ok = True
        self.fail_edges = False
        self.drop_edge = False
        self.writes = 0
        self.constraints = [dict(name="kg21_event_id", type="UNIQUENESS", entityType="NODE",
                                 labelsOrTypes=["Event"], properties=["record_id"], ownedIndex="kg21_event_id"),
                            dict(name="kg21_entity_id", type="UNIQUENESS", entityType="NODE",
                                 labelsOrTypes=["Entity"], properties=["entity_id"], ownedIndex="kg21_entity_id")]
        for kind in s.RELATIONSHIP_TARGETS:
            name = f"kg21_{kind.lower()}_id"
            self.constraints.append(dict(name=name, type="RELATIONSHIP_UNIQUENESS", entityType="RELATIONSHIP",
                                         labelsOrTypes=[kind], properties=["rel_id"], ownedIndex=name))
        self.indexes = [dict(name=x["ownedIndex"], type="RANGE", entityType=x["entityType"],
                             labelsOrTypes=x["labelsOrTypes"], properties=x["properties"],
                             owningConstraint=x["name"], state="ONLINE") for x in self.constraints]
        for name, label, fields in [
            ("kg21_event_scope_class_time", "Event", ["environment_id", "class_uid", "record_time_ms"]),
            ("kg21_event_sensor_flow", "Event", ["environment_id", "sensor_scope", "native_flow_id"]),
            ("kg21_auth_host_time", "Authentication", ["environment_id", "host_scope", "record_time_ms"]),
            ("kg21_entity_value", "Entity", ["environment_id", "entity_type", "identity_value"]),
        ]:
            self.indexes.append(dict(name=name, type="RANGE", entityType="NODE", labelsOrTypes=[label],
                                     properties=fields, owningConstraint=None, state="ONLINE"))

    def session(self, *, database):
        assert database == "neo4j"
        return self

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        pass

    def execute_write(self, fn):
        before = deepcopy((self.nodes, self.edges))
        try:
            return fn(self)
        except Exception:
            self.nodes, self.edges = before
            raise

    def run(self, query, **params):
        if query.startswith("CALL db.info"):
            return Result([self.identity])
        if query.startswith("CALL dbms.components"):
            return Result([{"version": "5.26.34", "edition": "community"}])
        if query.startswith("SHOW CONSTRAINTS"):
            return Result(self.constraints if self.catalog_ok else [])
        if query.startswith("SHOW INDEXES"):
            return Result(self.indexes)
        if query.startswith("MATCH (n)"):
            return Result(self.nodes)
        if query.startswith("MATCH (a)-[r]"):
            return Result(self.edges)
        if query.startswith("UNWIND"):
            self.writes += 1
            if "MERGE (n:" in query:
                base = "Event" if "MERGE (n:Event" in query else "Entity"
                label = query.split("SET n:")[1].split()[0]
                self.nodes.extend(dict(labels=[base, label], props=deepcopy(row["props"])) for row in params["rows"])
            else:
                if self.fail_edges:
                    raise RuntimeError("injected write failure")
                if not self.drop_edge:
                    self.edges.extend(deepcopy(params["rows"]))
            return Result()
        raise AssertionError(query)


def test_write_and_exact_replay(engine):
    d = Driver()
    i = checked(engine, payload=DATA)
    status, expected = p.project_snapshot(d, [i], engine, target())
    assert status == "PROJECTED" and len(d.nodes) == 4 and len(d.edges) == 3
    assert p.read_snapshot(d) == expected
    writes = d.writes
    assert p.project_snapshot(d, [i], engine, target()) == ("ALREADY_PROJECTED", expected)
    assert d.writes == writes


@pytest.mark.parametrize("problem", ["database", "constraints", "index", "foreign", "partial", "conflict", "stale_edge"])
def test_fail_closed(engine, problem):
    d = Driver()
    i = checked(engine, payload=DATA)
    if problem == "database":
        d.identity["id"] = "wrong"
    elif problem == "constraints":
        d.catalog_ok = False
    elif problem == "index":
        d.indexes[0]["state"] = "POPULATING"
    elif problem == "foreign":
        d.nodes = [{"labels": ["EntityRef"], "props": {}}]
    else:
        p.project_snapshot(d, [i], engine, target())
        if problem == "partial":
            d.edges.pop()
        elif problem == "conflict":
            d.nodes[0]["props"]["account_label"] = "other"
        else:
            d.edges.append(deepcopy(d.edges[0]))
    before = deepcopy((d.nodes, d.edges, d.writes))
    with pytest.raises(s.SchemaV21Error):
        p.project_snapshot(d, [i], engine, target())
    assert (d.nodes, d.edges, d.writes) == before


@pytest.mark.parametrize("failure", ["fail_edges", "drop_edge"])
def test_atomic_failure(engine, failure):
    d = Driver()
    setattr(d, failure, True)
    with pytest.raises((RuntimeError, s.SchemaV21Error)):
        p.project_snapshot(d, [checked(engine, payload=DATA)], engine, target())
    assert not d.nodes and not d.edges


def test_modified_payload_same_id_rejected(engine):
    d = Driver()
    p.project_snapshot(d, [checked(engine, payload=DATA)], engine, target())
    with pytest.raises(s.SchemaV21Error, match="existing graph differs"):
        p.project_snapshot(d, [checked(engine, payload={"user": {"name": "other"}})], engine, target())
