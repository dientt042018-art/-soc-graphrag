"""Focused coverage of FIX.05C.1 using the pinned compiled OCSF schema."""

from copy import deepcopy
from dataclasses import replace

import pytest

from soc_graphrag.cdm_core.mapping_engine import (
    ClassificationEngine,
    ConfigPreflight,
    ConfigurationError,
    EventBuilder,
    MappingInput,
    MappingRuntime,
    RuleIndex,
)
from soc_graphrag.cdm_core.mapping_engine.models import TransformCall
from soc_graphrag.cdm_core.mapping_engine.references import SourceReference
from soc_graphrag.cdm_core.mapping_engine.transform_executor import TransformExecutor
from soc_graphrag.cdm_core.mapping_engine.transform_runtime_types import TransformInput, TransformStatus

from ._fixtures import draft, envelope, write_config


def rule(id_, source, target, transform=None, **extra):
    return {"id": id_, "inputs": [source], "to": target, **extra, **(
        {"transforms": [{"name": transform}]} if transform else {}
    )}


def config_for(uid, producer, event_type, activity, rules, required):
    config = draft()
    config["identity"]["mapping_id"] = f"fixture.{producer}.{event_type}"
    config["match"] = {"producer_type": producer, "original_event_type": event_type, "when": []}
    config["target"].update(class_uid=uid, activity_id=activity)
    config["constants"] = [{"id": "severity", "to": "severity_id", "value": 0}]
    config["field_rules"] = [rule("time", "record#/timestamp", "time", "iso_to_epoch_ms"), *rules]
    config["quality_policy"]["required_targets"] = ["time", *required]
    config["unmapped_policy"]["allow"] = []
    return config


def dns_config():
    return config_for(4003, "suricata", "dns", {"ref": "record#/dns/type", "table": {"query": 1, "answer": 2}}, [
        rule("ip", "record#/src_ip", "src_endpoint.ip", "normalize_ip"),
        rule("query", "record#/dns/rrname", "query.hostname"),
    ], ["src_endpoint.ip"])


def alert_config():
    return config_for(2004, "suricata", "alert", 1, [
        rule("uid", "provenance#/record_uid", "finding_info.uid", on_issue="block"),
        {"id": "evidence", "for_each": "record#", "singleton": True, "to": "evidences", "on_issue": "block", "fields": [
            rule("src", "item#/src_ip", "src_endpoint.ip", "normalize_ip", on_issue="block"),
            rule("dst", "item#/dest_ip", "dst_endpoint.ip", "normalize_ip", on_issue="block"),
        ]},
    ], ["finding_info.uid", "evidences.src_endpoint.ip", "evidences.dst_endpoint.ip"])


def apache_config():
    return config_for(4002, "apache", "http_request", {"ref": "record#/method", "table": {"GET": 3, "HEAD": 4, "OPTIONS": 5, "POST": 6}}, [
        rule("method", "record#/method", "http_request.http_method"),
        rule("path", "record#/target", "http_request.url.path", "http_target_path"),
        rule("query", "record#/target", "http_request.url.query_string", "http_target_query"),
    ], ["http_request.http_method"])


def services(tmp_path, config):
    prepared = ConfigPreflight().load(write_config(tmp_path, config), allow_draft=True)
    index = RuleIndex([prepared])
    return prepared, ClassificationEngine(index), MappingRuntime(index), EventBuilder(index)


def build(services_, wire):
    _, classifier, runtime, builder = services_
    classification = classifier.classify(wire)
    assert classification.status == "CLASSIFIED"
    result = runtime.execute(MappingInput.model_validate(wire), classification)
    assert result.committable, result.mapping_issues
    built = builder.build(result)
    assert built.event_build_status == "BUILT", built.issues
    return classification, result, built.candidate_event


def dns_wire(token):
    return envelope("suricata", "dns", {"timestamp": "2024-01-01T00:00:00Z", "src_ip": "192.0.2.10", "dns": {"type": token, "rrname": "example.org"}})


@pytest.mark.parametrize(("token", "activity"), [("query", 1), ("answer", 2)])
def test_dynamic_dns_reference_and_event(tmp_path, token, activity):
    svc = services(tmp_path, dns_config())
    prepared, classifier, runtime, builder = svc
    assert [ref.activity_id for ref in prepared.references] == [1, 2]
    classified, result, candidate = build(svc, dns_wire(token))
    assert classified.selected_mapping_ref == result.mapping_ref
    assert candidate["activity_id"] == activity
    assert candidate["type_uid"] == 400300 + activity
    assert result.activity_token == token
    assert any(use.source_ref == "record#/dns/type" and use.read_for_classification for use in result.unmapped_tracking)


@pytest.mark.parametrize("token", ["unknown", "", None, 1, True, {}, []])
def test_dynamic_invalid_activity_rejected(tmp_path, token):
    _, classifier, _, _ = services(tmp_path, dns_config())
    assert classifier.classify(dns_wire(token)).status == "INPUT_INVALID"


def test_dynamic_missing_and_reference_tampering(tmp_path):
    svc = services(tmp_path, dns_config())
    prepared, classifier, runtime, builder = svc
    wire = dns_wire("query")
    del wire["parsed_record"]["data"]["dns"]["type"]
    assert classifier.classify(wire).status == "INPUT_INVALID"
    classified, result, _ = build(svc, dns_wire("query"))
    changed = MappingInput.model_validate(dns_wire("answer"))
    assert not runtime.execute(changed, classified).committable
    assert builder.build(replace(result, mapping_ref=prepared.references[1])).event_build_status == "REJECTED"
    assert builder.build(replace(result, activity_token=None)).event_build_status == "REJECTED"
    assert runtime.index.get_prepared(prepared.reference.model_copy(update={"config_sha256": "bad"})) is None
    assert runtime.index.get_prepared(prepared.reference.model_copy(update={"type_uid": 400399})) is None


@pytest.mark.parametrize(("selector", "code"), [
    ({"ref": "record#/dns/type", "table": {"query": 123}}, "UNKNOWN_ACTIVITY"),
    ({"ref": "context#/source_type", "table": {"dns": 1}}, "INVALID_ACTIVITY_SOURCE"),
    ({"ref": "record#", "table": {"dns": 1}}, "INVALID_ACTIVITY_SOURCE"),
])
def test_selector_preflight_rejects_bad_plan(tmp_path, selector, code):
    config = dns_config()
    config["target"]["activity_id"] = selector
    with pytest.raises(ConfigurationError) as exc:
        services(tmp_path, config)
    assert exc.value.issue.code == code


def alert_wire():
    wire = envelope("suricata", "alert", {"timestamp": "2024-01-01T00:00:00Z", "src_ip": "192.0.2.1", "dest_ip": "192.0.2.2", "unrelated": "raw-only", "finding_info": {"uid": "untrusted"}})
    wire["provenance"]["raw_refs"] = [{"kind": "cdm.raw.record.v1", "environment_id": "fixture-environment", "source_id": "fixture-source", "raw_record_id": "fixture:1", "sha256": "a" * 64, "adaptation_pointer": ""}]
    return wire


def test_finding_uid_replay_and_singleton_evidence(tmp_path):
    svc = services(tmp_path, alert_config())
    wire = alert_wire()
    _, result, first = build(svc, wire)
    assert first["evidences"] == [{"src_endpoint": {"ip": "192.0.2.1"}, "dst_endpoint": {"ip": "192.0.2.2"}}]
    uid = first["finding_info"]["uid"]
    assert uid.startswith("soc:raw:") and len(uid) == 72
    replay = deepcopy(wire)
    replay["provenance"].update(processing_run_id="new-run", processing_unit_id="new-unit")
    assert build(svc, replay)[2]["finding_info"]["uid"] == uid
    replay["provenance"]["raw_refs"][0]["raw_record_id"] = "fixture:2"
    assert build(svc, replay)[2]["finding_info"]["uid"] != uid
    uses = {use.source_ref: use for use in result.unmapped_tracking if use.array_rule_id is None}
    assert uses["record#/src_ip"].consumed_by_mapping
    assert uses["record#/unrelated"].retained_only_in_raw
    assert uses["record#/finding_info/uid"].retained_only_in_raw


@pytest.mark.parametrize("bad", ["missing", "wrong-scope", "bad-hash", "multiple", "invalid-ip"])
def test_missing_evidence_or_invalid_raw_reference_blocks_finding(tmp_path, bad):
    _, classifier, runtime, builder = services(tmp_path, alert_config())
    wire = alert_wire()
    refs = wire["provenance"]["raw_refs"]
    if bad == "missing":
        refs[0].pop("raw_record_id")
    elif bad == "wrong-scope":
        refs[0]["source_id"] = "another-source"
    elif bad == "bad-hash":
        refs[0]["sha256"] = "bad"
    elif bad == "multiple":
        refs.append(deepcopy(refs[0]))
    else:
        wire["parsed_record"]["data"]["src_ip"] = "not-an-ip"
    result = runtime.execute(MappingInput.model_validate(wire), classifier.classify(wire))
    assert not result.committable
    assert builder.build(result).event_build_status == "REJECTED"


def test_singleton_non_object_source_rejected(tmp_path):
    config = alert_config()
    config["field_rules"][-1]["for_each"] = "record#/wrong"
    _, classifier, runtime, _ = services(tmp_path, config)
    wire = alert_wire()
    wire["parsed_record"]["data"]["wrong"] = [{"src_ip": "192.0.2.1"}]
    result = runtime.execute(MappingInput.model_validate(wire), classifier.classify(wire))
    assert not result.committable
    assert any(issue.code == "INVALID_ARRAY_SOURCE" for issue in result.mapping_issues)


def test_singleton_primitive_target_rejected(tmp_path):
    config = dns_config()
    config["field_rules"].append({"id": "bad", "for_each": "record#", "singleton": True, "to": "metadata.labels", "fields": [rule("label", "item#/label", ".")]})
    with pytest.raises(ConfigurationError) as exc:
        services(tmp_path, config)
    assert exc.value.issue.code == "INVALID_ARRAY_TARGET"


def transform(name, value, **params):
    return TransformExecutor().execute([TransformInput.from_value(value)], [TransformCall(name=name, params=params)])


@pytest.mark.parametrize(("text", "expected"), [
    ("1642999060.603", 1642999060603), ("0", 0), ("0001.2", 1200), ("-0.0001", -1),
    ("0.123456", 123), ("-0.123456", -124), ("9223372036854775.807", 2**63 - 1),
    ("-9223372036854775.808", -(2**63)),
])
def test_decimal_exact(text, expected):
    result = transform("unix_decimal_seconds_to_ms", text)
    assert result.status == TransformStatus.SUCCESS and result.value == expected


@pytest.mark.parametrize("value", ["", "1e3", " 1.2", "NaN", "1.", ".1", True, 1.0, "9223372036854775.808", "-9223372036854775.809", "9" * 10000])
def test_decimal_rejects_invalid(value):
    assert transform("unix_decimal_seconds_to_ms", value).status == TransformStatus.INVALID


def test_decimal_explicit_range():
    assert transform("unix_decimal_seconds_to_ms", "1.123", max_ms=1122).status == TransformStatus.INVALID


@pytest.mark.parametrize(("token", "activity"), [("GET", 3), ("HEAD", 4), ("OPTIONS", 5), ("POST", 6)])
def test_http_candidate(tmp_path, token, activity):
    svc = services(tmp_path, apache_config())
    wire = envelope("apache", "http_request", {"timestamp": "2024-01-01T00:00:00Z", "method": token, "target": "/index.php?id=5&x=%2F"})
    candidate = build(svc, wire)[2]
    assert candidate["activity_id"] == activity
    assert candidate["type_uid"] == 400200 + activity
    assert candidate["http_request"]["url"] == {"path": "/index.php", "query_string": "id=5&x=%2F"}


@pytest.mark.parametrize(("target", "path", "query"), [("/abc", "/abc", None), ("//foo?a=1", "//foo", "a=1"), ("http://example.org/p?q=1", "/p", "q=1"), ("/p?", "/p", ""), ("*", None, None)])
def test_http_components(target, path, query):
    for name, expected in [("http_target_path", path), ("http_target_query", query)]:
        result = transform(name, target)
        if expected is None:
            assert result.status == TransformStatus.MISSING
        else:
            assert result.status == TransformStatus.SUCCESS and result.value == expected


@pytest.mark.parametrize("target", ["", "a/b", "host:443", "/abc#fragment", "/a b", "http://", "http://x:99999/a", "http://u:p@example.org/a"])
def test_http_invalid_forms(target):
    assert transform("http_target_path", target).status == TransformStatus.INVALID
    assert transform("http_target_query", target).status == TransformStatus.INVALID


def test_provenance_namespace_rejects_arbitrary_access():
    with pytest.raises(ValueError):
        SourceReference.parse("provenance#/raw_refs")
