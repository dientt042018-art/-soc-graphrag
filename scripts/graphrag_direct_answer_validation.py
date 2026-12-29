"""Evaluate Direct Answer on frozen projections without running QU or the reader."""
import argparse
import hashlib
import json
import re
from types import SimpleNamespace
from unittest.mock import patch
from uuid import UUID

import httpx

from deepseek_quality01b import DATA, PROJECT_ROOT, Settings, configured
from quality01c_inference import ObservedClient
from quality03b_frozen_responses import frozen_result, load_fixtures, traces
from soc_graphrag.infrastructure.llm import ErrorCode, LLMError, StructuredResponse
from soc_graphrag.infrastructure.sqlite import SQLiteDatabase
from soc_graphrag.modules.graphrag.context import load_catalog
from soc_graphrag.modules.graphrag.response_generation.generation import (
    SCHEMA, SYSTEM, TECHNICAL_ID, answer_payload, direct_answer, redact,
)
from soc_graphrag.modules.graphrag.workspace import workspace
from soc_graphrag.modules.source_registry.scope import load_scope_plan


def load(name):
    return json.loads((DATA / name).read_text(encoding="utf-8-sig"))


def walk(value):
    if isinstance(value, dict):
        yield value
        for child in value.values():
            yield from walk(child)
    elif isinstance(value, list):
        for child in value:
            yield from walk(child)


def serialize(frozen, mode):
    with (patch("soc_graphrag.modules.graphrag.workspace.run", return_value=frozen),
          patch("soc_graphrag.modules.graphrag.workspace.grant", return_value="fixture")):
        return workspace(None, SimpleNamespace(mode=mode), client=object())


def parity(before, after):
    for key in ("graph", "evidence", "stages", "context", "status", "diagnostics", "evidence_limited"):
        assert after[key] == before[key], key
    for key in ("citations", "coverage", "objective_results", "retrieval_status", "limitations"):
        assert after["response"][key] == before["response"][key], key
    assert after["experiment"]["sections"] == before["experiment"]["sections"]


def main(live):
    base, budget = (traces(name) for name in ("graphrag-context-live.jsonl", "graphrag-context-budget-live.jsonl"))
    acceptance = load("quality04-workspace-acceptance.json")
    registered = load("quality02d-preregistered.json")
    assert base[-1]["snapshot_after"] == budget[-1]["snapshot_after"] == registered["snapshot"] == acceptance["snapshot"]
    u43 = next(row["workspace_request"] for row in load("simp01b/adjudication.json") if row["case_id"] == "U43")
    cases = {
        "N03": (base[0]["requests"]["N03"], next(row["response"] for row in base[1:-1] if row["case"] == "N03")),
        "N07": (budget[0]["requests"]["N07"], next(row["response"] for row in budget[1:-1] if row["case"] == "N07")),
        "U15": (registered["panel"]["U15"], acceptance["responses"]["U15"]),
        "U43": (u43, acceptance["responses"]["U43"]),
    }
    settings = Settings()
    plan = load_scope_plan(PROJECT_ROOT / settings.graphrag_replay_plan) if settings.graphrag_replay_plan else None
    first = cases["U15"][1]["context"]
    catalog = load_catalog(SQLiteDatabase(settings.sqlite_database), target_id=UUID(first["graph_target_id"]),
                           target_name="neo4j", plan=plan)
    environment = next(env for env in catalog.environments if str(env.id) == first["environment_id"])
    source_labels = {str(source.id): source.name for source in environment.sources}
    receipt = {"instruction": SYSTEM, "schema": SCHEMA, "snapshot": registered["snapshot"], "cases": {}}
    prepared = {}
    for case, (request, before) in cases.items():
        if case not in ("U15", "U43"):
            continue
        frozen = frozen_result(before)
        projection = frozen["projection"]
        context = before["context"]
        time = request.get("time") or {}
        projection["authority"].update(start_ms=time.get("start_ms") or 0,
                                       end_ms=time["end_ms"] if time.get("end_ms") is not None else 2**53 - 1)
        permitted = ({context["selected_source_id"]} if context.get("selected_source_id") else
                     source_labels.keys() if context["allow_all_sources"] else set(context["allowed_source_ids"]))
        labels = {key: source_labels[key] for key in permitted}
        events = {row["props"]["record_id"]: row["props"] for row in before["graph"]["events"]}
        for event in events.values():
            assert event["environment_id"] == context["environment_id"] and event["source_id"] in permitted
            assert set(projection["authority"]["scopes"]).intersection(event.get(field) for field in (
                "host_scope", "sensor_scope", "account_observation_scope"))
            assert projection["authority"]["start_ms"] <= event["record_time_ms"] <= projection["authority"]["end_ms"]
        selected = []
        for ref in request.get("selected_objects", []):
            event = events[ref["id"]]
            assert event["projection_fingerprint"] == ref["projection_fingerprint"]
            selected.append(event)
        options = {"source_labels": labels, "selected": selected}
        _, encoded = answer_payload(request["question"], projection, 12000, **options)
        data = json.loads(encoded)
        assert data["sample"] and data["sample"].keys() <= projection["citations"].keys()
        assert not TECHNICAL_ID.search(encoded) and len(encoded.encode()) <= 12000
        forbidden = {"archive_grants", "raw_payload", "payload_sha256", "projection_fingerprint", "record_id", "source_id"}
        assert not any(forbidden.intersection(item) for item in walk(data))
        assert all(node == {"scope_eligible": False} for node in walk(data) if node.get("scope_eligible") is False)
        pairs = [sample["fact"] for sample in data["sample"].values() if sample["kind"] == "pair"]
        assert all(all(pair.get(field) for field in ("seed", "match", "rule", "outcome", "reason")) for pair in pairs)
        if case in ("N03", "N07"):
            assert len(pairs) == (3 if case == "N03" else 1)
        if case == "N07":
            assert data["selected"][0]["event"] == pairs[0]["seed"]["event"]
            assert data["coverage"][1]["outputs"][0]["conditions"]["observed_account"] == "jhall"
        if case == "U15":
            assert len({node["entity"] for node in walk(data) if node.get("scope_eligible")}) == 2
            assert {atom["fact"]["source_event_type"] for atom in data["sample"].values()
                    if "filtered_traversal" in atom["fact"]} >= {"alert", "http_request"}
            assert not any(key in encoded for key in ('"direction"', '"edge_id"', '"precision"', '"links"'))
            for atom in data["sample"].values():
                fact = atom["fact"]
                if "filtered_traversal" in fact:
                    traversal = fact["filtered_traversal"]
                    assert traversal["event_role"] == "SOURCE_IP"
                    scope = traversal["seed_entity"]["scope"]
                    assert scope in fact["scopes"]
                    assert scope["label"].startswith("sensor:" if fact["source_event_type"] == "alert" else "host:")
        if case == "U43":
            assert data["sampled"] and data["coverage"][0]["outputs"][0]["next_offset"] == 50
            assert any(atom["fact"].get("count") == 72 and atom["fact"].get("exact") for atom in data["sample"].values())

        baseline = serialize(frozen, before["response"]["mode"])
        parity(before, baseline)
        assert baseline["response"]["answer"] == before["response"]["answer"]
        code = next(iter(data["sample"]))
        for text, failure in ((json.dumps({"paragraphs": [{"text": "Nội dung thử nghiệm 1", "citations": [code]}]}), None),
                              ('{"paragraphs":[{"text":"Sai citation","citations":["E999"]}]}', "ANSWER_UNKNOWN_CITATION"),
                              ('{"paragraphs":[]}', "EMPTY_ANSWER"), (None, "TIMEOUT")):
            trial = {**frozen, "projection": dict(projection)}

            def scripted(_system, wire, _schema):
                assert wire == encoded
                if text is None:
                    raise LLMError(ErrorCode.TIMEOUT)
                return StructuredResponse(text)

            direct_answer(request["question"], trial["projection"], SimpleNamespace(generate=scripted), **options)
            actual = serialize(trial, before["response"]["mode"])
            parity(before, actual)
            assert actual["response"]["generation"]["error"] == failure
            assert actual["response"]["answer"] == (baseline["response"]["answer"] if failure else f"Nội dung thử nghiệm 1 [{code}]")
        receipt["cases"][case] = {"payload_sha256": hashlib.sha256(encoded.encode()).hexdigest(),
                                  "sampled": data["sampled"], "bytes": len(encoded.encode()), "citations": len(data["sample"])}
        prepared[case] = (request, before, frozen, encoded, options)

    fixtures = load_fixtures()
    restricted = frozen_result(fixtures["partial_count"])["projection"]
    _, encoded = answer_payload("password=synthetic-secret", restricted, 12000)
    hidden = [node for node in walk(json.loads(encoded)) if node.get("scope_eligible") is False]
    assert hidden and all(node == {"scope_eligible": False} for node in hidden) and "synthetic-secret" not in encoded
    empty = frozen_result(fixtures["empty_identity"])["projection"]
    direct_answer("Any identity?", empty, None)
    assert not empty.get("model_calls")
    path = frozen_result(fixtures["H02"])["projection"]
    _, encoded = answer_payload("Physical links", path, 12000)
    paths = [atom["fact"] for atom in json.loads(encoded)["sample"].values() if atom["kind"] == "physical_path"]
    assert paths and all(fact["links"] and fact["events"] and fact["entity"] for fact in paths)
    for fact in paths:
        for link in fact["links"]:
            assert link["from_event"] in {event["event"] for event in fact["events"]}
            assert link["to_entity"] == fact["entity"]["entity"] and link["role"] == fact["role"]
    receipt["local_checks"] = {"scripted_trials": 8, "empty_skip": True, "restricted_endpoints": len(hidden),
                               "physical_paths": len(paths)}
    if not live:
        (DATA / "direct-semantics-preflight.json").write_text(json.dumps(receipt, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps(receipt["cases"]), flush=True)
        return
    assert load("direct-semantics-preflight.json") == receipt

    settings = configured()
    prepared = {"U15": prepared["U15"]}
    with (DATA / "direct-semantics-live.jsonl").open("x", encoding="utf-8") as stream:
        def save(record):
            print(json.dumps(record, ensure_ascii=False), file=stream, flush=True)

        save({"preflight": receipt, "order": list(prepared)})
        for case, (request, before, frozen, encoded, options) in prepared.items():
            captured = {}

            class Wire(httpx.HTTPTransport):
                def handle_request(self, request):
                    body = json.loads(request.read())
                    assert "payload" not in captured and str(request.url) == "https://api.deepseek.com/responses"
                    assert body["input"] == encoded and body["instructions"] == SYSTEM
                    assert body["text"]["format"]["schema"] == SCHEMA and body["store"] is False
                    captured["payload"] = body
                    response = super().handle_request(request)
                    response.read()
                    if response.is_success:
                        result = response.json()
                        captured["incomplete_details"] = result.get("incomplete_details")
                        captured["raw_output"] = [TECHNICAL_ID.sub("[redacted-id]", redact(part["text"]))
                                                  for item in result.get("output", ()) if item.get("type") == "message"
                                                  for part in item.get("content", ()) if part.get("type") == "output_text"]
                    return response

            client = ObservedClient(settings, "D", transport=Wire(retries=0))
            direct_answer(request["question"], frozen["projection"], client, **options)
            after = serialize(frozen, before["response"]["mode"])
            parity(before, after)
            assert len(client.calls) == 1
            response = after["response"]
            save({"case": case, "wire": captured, "calls": client.calls,
                  "before": before["response"]["answer"], "after": response["answer"],
                  "generation": response["generation"], "coverage": response["coverage"]})
            print(f"{case} {response['generation']['llm_status']}", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--authorized-live", action="store_true")
    main(parser.parse_args().authorized_live)
