"""Rule-level tests; real pipeline verification is the separate FIX.05E hook."""

import importlib.util
import sys
from dataclasses import replace
from pathlib import Path

import pytest

_PATH = Path(__file__).resolve().parents[2] / "scripts" / "kg08r4_correlation.py"
_SPEC = importlib.util.spec_from_file_location("kg08r4_correlation", _PATH)
assert _SPEC is not None and _SPEC.loader is not None
m = importlib.util.module_from_spec(_SPEC)
sys.modules[_SPEC.name] = m
_SPEC.loader.exec_module(m)


def pair(kind="alert", fid="9007199254740993"):
    endpoints = {"src_endpoint": {"ip": "192.0.2.1", "port": 12345},
                 "dst_endpoint": {"ip": "192.0.2.2", "port": 443}}
    p = {"time": 1050, "unmapped": {"suricata_flow_id": fid, "suricata_proto": "TCP"},
         "connection_info": {"protocol_num": 6}}
    if kind == "alert":
        p["evidences"] = [endpoints]
    else:
        p.update(endpoints)
    flow = {**endpoints, "start_time": 1000, "end_time": 1100,
            "connection_info": {"protocol_num": 6}, "unmapped": {"suricata_flow_id": fid}}
    return (m.Event("a", "a", "env", kind, p, sensor="s"),
            m.Event("b", "b", "env", "flow", flow, sensor="s"))


@pytest.mark.parametrize("kind", ["alert", "dns"])
def test_exact_flow_id_above_js_safe_integer(kind):
    a, b = pair(kind)
    assert m.compare_flow(a, b) == "IDENTIFIER_MATCH_MS"
    wrong = {**b.payload, "unmapped": {"suricata_flow_id": "9007199254740992"}}
    assert m.compare_flow(a, replace(b, payload=wrong)) == "NO_MATCH"


@pytest.mark.parametrize("changes,expected", [
    ({"environment": "other"}, "NO_MATCH"),
    ({"sensor": "other"}, "NO_MATCH"),
    ({"sensor": None}, "INSUFFICIENT"),
    ({"scope_status": "REJECTED_SCOPE"}, "INSUFFICIENT"),
])
def test_scope_controls(changes, expected):
    a, b = pair()
    assert m.compare_flow(a, replace(b, **changes)) == expected


@pytest.mark.parametrize("changes,expected", [
    ({"start_time": 1051}, "NO_MATCH"),
    ({"end_time": 1049}, "NO_MATCH"),
    ({"end_time": 999}, "INSUFFICIENT"),
    ({"start_time": None}, "INSUFFICIENT"),
    ({"connection_info": {"protocol_num": 17}}, "NO_MATCH"),
    ({"src_endpoint": {"ip": "192.0.2.1", "port": 12346}}, "NO_MATCH"),
    ({"src_endpoint": {"ip": "192.0.2.1"}}, "INSUFFICIENT"),
    ({"unmapped": {"suricata_flow_id": 9007199254740993}}, "INSUFFICIENT"),
])
def test_flow_controls(changes, expected):
    a, b = pair()
    assert m.compare_flow(a, replace(b, payload={**b.payload, **changes})) == expected


def test_bidirectional_tuple_and_no_cross_evidence_mix():
    a, b = pair()
    reverse = {**b.payload, "src_endpoint": b.payload["dst_endpoint"],
               "dst_endpoint": b.payload["src_endpoint"]}
    assert m.compare_flow(a, replace(b, payload=reverse)) == "IDENTIFIER_MATCH_MS"
    two = {**a.payload, "evidences": [{"src_endpoint": reverse["src_endpoint"]},
                                      {"dst_endpoint": reverse["dst_endpoint"]}]}
    assert m.compare_flow(replace(a, payload=two), b) == "INSUFFICIENT"


def test_multiple_matches_retained():
    a, b = pair()
    c = replace(b, record_id="c", event_id="c")
    assert list(m.predict([a, b, c])["EC.01"].values()) == ["IDENTIFIER_MATCH_MS"]*2


def ssh_audit():
    p = {"time": 10000, "user": {"name": "alice"}, "src_endpoint": {"ip": "192.0.2.1"}}
    return (m.Event("s", "s", "env", "ssh", {**p, "unmapped": {"openssh_sshd_pid": 42}},
                    host="host", account_observation="labels"),
            m.Event("u", "u", "env", "user_acct", {**p, "actor": {"process": {"pid": 42}}},
                    host="host", account_observation="labels"))


@pytest.mark.parametrize("changes,expected", [
    ({"host": "other"}, "NO_MATCH"),
    ({"account_observation": "other"}, "NO_MATCH"),
    ({"account_observation": None}, "INSUFFICIENT"),
    ({"environment": "other"}, "NO_MATCH"),
])
def test_ssh_scope(changes, expected):
    a, b = ssh_audit()
    assert m.compare_ssh_audit(a, replace(b, **changes)) == expected


@pytest.mark.parametrize("changes,expected", [
    ({"time": 12000}, "OBSERVATION_CANDIDATE"),
    ({"time": 12001}, "NO_MATCH"),
    ({"actor": {"process": {"pid": 43}}}, "NO_MATCH"),
    ({"actor": {}}, "INSUFFICIENT"),
    ({"user": {"name": "Alice"}}, "NO_MATCH"),
    ({"src_endpoint": {"ip": "192.0.2.5"}}, "NO_MATCH"),
    ({"src_endpoint": {}}, "INSUFFICIENT"),
])
def test_ssh_field_controls(changes, expected):
    a, b = ssh_audit()
    assert m.compare_ssh_audit(a, replace(b, payload={**b.payload, **changes})) == expected


def test_observation_not_promoted_to_authoritative_match():
    a, b = ssh_audit()
    refs = {r: set() for r in m.EXPECTED}
    refs["EC.03"] = {("s", "u")}
    report = m.evaluate(m.predict([a, b]), refs)
    assert report["EC.03-O"]["recovered"] == [("s", "u")]
    assert report["EC.03-O"]["status"] == "CANDIDATE_ONLY"
    assert report["EC.03"]["status"] == "BLOCKED"
    assert report["EC.04"]["status"] == report["EC.05"]["status"] == "BLOCKED"


def test_evaluation_distinguishes_missing_and_insufficient():
    refs = {r: set() for r in m.EXPECTED}
    refs["EC.01"] = {("a", "b"), ("c", "d"), ("e", "f")}
    preds = {"EC.01": {("a", "b"): "IDENTIFIER_MATCH_MS", ("c", "d"): "NO_MATCH",
                       ("e", "f"): "INSUFFICIENT", ("g", "h"): "IDENTIFIER_MATCH_MS"}}
    result = m.evaluate(preds, refs)["EC.01"]
    assert result["recovered"] == [("a", "b")]
    assert result["missed"] == [("c", "d")]
    assert result["unverifiable"] == [("e", "f")]
    assert result["additional"] == [("g", "h")]
    assert result["precision_against_reference"] == 0.5
