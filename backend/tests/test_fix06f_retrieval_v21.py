"""Actual A-D builders with a scripted read driver; not a Cypher interpreter."""
import ast
from pathlib import Path

import pytest
from test_fix06b_mapping_v21 import ALERT, AUDIT, DNS, EVENT, FLOW, HTTP, SSH, TIME
from test_fix06b_mapping_v21 import engine as mapping_engine
from test_fix06c_resolution_v21 import modify_identity
from test_fix06d_projection_v21 import DATA, Driver, Result, build, checked, target

from soc_graphrag.modules.knowledge_graph import retrieval_rules_v21 as rules
from soc_graphrag.modules.knowledge_graph import retrieval_v21 as q
from soc_graphrag.modules.knowledge_graph import schema_v21 as s

ROOT = Path(__file__).resolve().parents[2]
engine = mapping_engine


class ReadDriver(Driver):
    def __init__(self, responses=()):
        super().__init__()
        self.responses = list(responses)
        self.calls = []

    def execute_read(self, fn):
        return fn(self)

    def execute_write(self, fn):
        raise AssertionError("read service used write transaction")

    def run(self, query, **params):
        if query.startswith("MATCH (e:") or query.startswith("MATCH (n:Entity)"):
            self.calls.append((query, params))
            assert not any(word in query for word in (" DELETE ", " MERGE ", " CREATE ", " SET "))
            return Result(self.responses.pop(0))
        return super().run(query, **params)


def reader(*responses):
    driver = ReadDriver(responses)
    return q.EvidenceReader(driver, target()), driver


def event_row(engine, mapping=SSH, payload=None):
    return build(engine, checked(engine, mapping, payload=payload or DATA)).events[0]


def test_promotion_matches_original_ast():
    # Formatting changes allowed, semantic changes require a new reviewed rule version.
    originals = {}
    for file in ("kg08r4_correlation.py", "fix06b_mapping_verification.py"):
        for node in ast.parse((ROOT / "scripts" / file).read_text()).body:
            if isinstance(node, (ast.FunctionDef, ast.ClassDef)):
                originals[node.name] = ast.dump(node, include_attributes=False)
    for node in ast.parse(Path(rules.__file__).read_text()).body:
        if isinstance(node, (ast.FunctionDef, ast.ClassDef)):
            assert ast.dump(node, include_attributes=False) == originals[node.name]


def test_query_pagination_and_scope(engine):
    a = event_row(engine)
    b = build(engine, modify_identity(checked(engine, payload=DATA), event_suffix="b")).events[0]
    service, driver = reader([a, b])
    result = service.events(class_uid=3002, observed_account="jhall", scope=a["props"]["account_observation_scope"], limit=1)
    assert result["items"] == [a] and result["truncated"] and result["next_offset"] == 1
    query, params = driver.calls[0]
    assert "jhall" not in query and params["account"] == "jhall" and params["take"] == 2
    assert params["env"] == target().environment_id and params["provenance"] == target().provenance_sha256


@pytest.mark.parametrize("kwargs", [{"limit": 0}, {"limit": 51}, {"limit": True}, {"offset": -1},
                                   {"start_ms": 5, "end_ms": 4}, {"class_uid": 9999},
                                   {"observed_ip": "192.0.2.1"}, {"observed_account": "jhall"},
                                   {"scope": "unverified"}, {"source_event_type": "login"}])
def test_invalid_filters(kwargs):
    service, driver = reader()
    with pytest.raises(s.SchemaV21Error):
        service.events(**kwargs)
    assert not driver.calls


def test_wrong_database_fails_before_query():
    service, driver = reader()
    driver.identity["id"] = "wrong"
    with pytest.raises(s.SchemaV21Error, match="database identity"):
        service.events()
    assert not driver.calls


def test_entity_value_parameterized(engine):
    plan = build(engine, checked(engine, payload=DATA))
    account = next(x for x in plan.entities if x["props"]["entity_type"] == "Account")
    service, driver = reader([account])
    val = "a' MATCH (x) DELETE x //"
    service.entities(entity_type="Account", value=val)
    query, args = driver.calls[0]
    assert val not in query and args["value"] == val


def test_traversal_role(engine):
    row = event_row(engine)
    service, driver = reader([row])
    assert service.entity_events("a"*64, role="HAS_ACCOUNT")["items"] == [row]
    assert "WITH DISTINCT e" in driver.calls[0][0]
    assert driver.calls[0][1]["role"] == "HAS_ACCOUNT"


def test_event_readback_and_occurrence_coverage(engine):
    plan = build(engine, checked(engine, DNS, activity=2, payload={"query": {"hostname": "_bad.example"}, "answers": [
        {"type": "A", "rdata": "192.0.2.1", "ttl": 10}, {"type": "A", "rdata": "192.0.2.1", "ttl": 20}]}))
    e = plan.events[0]
    entities = {x["props"]["entity_id"]: x for x in plan.entities}
    edges = [{"type": x["type"], "props": x["props"], "entity_labels": entities[x["entity_id"]]["labels"],
              "entity_props": entities[x["entity_id"]]["props"]} for x in plan.relationships]
    service, _ = reader([e], edges)
    result = service.event(e["props"]["record_id"])
    assert len(result["relationships"]) == 2 and {x["props"]["ttl"] for x in result["relationships"]} == {10, 20}
    assert any(x["identity_status"] == "FALLBACK_ONLY" for x in result["observations"])
    service, _ = reader([e], edges[:1])
    with pytest.raises(s.SchemaV21Error, match="coverage"):
        service.event(e["props"]["record_id"])


def test_isolated_event_and_missing(engine):
    row = event_row(engine, HTTP, {"src_endpoint": {"ip": "127.0.0.1"}})
    service, _ = reader([row], [])
    result = service.event(row["props"]["record_id"])
    assert not result["relationships"] and result["raw_reference_pins"]
    service, _ = reader([])
    assert service.event(str(EVENT)) is None


@pytest.mark.parametrize("rule,source", [("EC.01", ALERT), ("EC.02", DNS)])
def test_flow_query_exact_rule(engine, rule, source):
    fid = "18446744073709551615"
    endpoints = {"src_endpoint": {"ip": "192.0.2.1", "port": 12000},
                 "dst_endpoint": {"ip": "192.0.2.2", "port": 53}}
    a_payload = {"unmapped": {"suricata_flow_id": fid, "suricata_proto": "UDP"},
                 "connection_info": {"protocol_num": 17}}
    a_payload.update({"evidences": [endpoints]} if source == ALERT else endpoints)
    seed = event_row(engine, source, a_payload)
    flow = {"unmapped": {"suricata_flow_id": fid}, "connection_info": {"protocol_num": 17},
            "start_time": TIME-10, "end_time": TIME+10} | endpoints
    b = build(engine, modify_identity(checked(engine, FLOW, payload=flow), event_suffix="flow")).events[0]
    bad = build(engine, modify_identity(checked(engine, FLOW, payload=flow | {"end_time": TIME-1}), event_suffix="bad")).events[0]
    service, driver = reader([seed], [b, bad])
    result = service.correlate(seed["props"]["record_id"], rule)
    assert result["status"] == "MATCHES" and len(result["matches"]) == 1
    assert result["matches"][0]["event"] == b
    assert driver.calls[1][1]["flow"] == fid
    assert result["candidate_outcomes"]["NO_MATCH"] == 1


def test_ssh_audit_candidate(engine):
    a = event_row(engine, SSH, DATA | {"unmapped": {"openssh_sshd_pid": 123}})
    b = build(engine, modify_identity(checked(engine, AUDIT, payload=DATA | {"actor": {"process": {"pid": 123}}}), event_suffix="audit")).events[0]
    service, driver = reader([a], [b])
    result = service.correlate(a["props"]["record_id"], "EC.03-O")
    assert result["matches"][0]["outcome"] == "OBSERVATION_CANDIDATE"
    assert driver.calls[1][1]["lo"] == TIME-2000
    assert driver.calls[1][1]["hi"] == TIME+2000


@pytest.mark.parametrize("rule", list(q.BLOCKED))
def test_blocked(rule):
    service, driver = reader()
    assert service.correlate(str(EVENT), rule)["status"] == "BLOCKED"
    assert not driver.calls


def test_missing_seed_and_insufficient(engine):
    service, _ = reader([])
    assert service.correlate(str(EVENT), "EC.01")["status"] == "SEED_NOT_FOUND"
    row = event_row(engine, SSH, DATA)
    service, driver = reader([row])
    assert service.correlate(str(EVENT), "EC.03-O")["status"] == "INSUFFICIENT_SEED"
    assert len(driver.calls) == 1
