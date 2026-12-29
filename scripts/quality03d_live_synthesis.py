"""One-shot evaluation of unchanged synthesis over frozen projections."""
import argparse
import hashlib
import json
import re
import time
from collections import Counter
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import httpx

from deepseek_quality01b import configured
from quality01c_inference import ObservedClient
from quality03b_frozen_responses import DATA, frozen_result, load_fixtures, traces
from soc_graphrag.modules.graphrag.response_generation.generation import (
    SCHEMA, SYSTEM, synthesis_payload, synthesize,
)
from soc_graphrag.modules.graphrag.workspace import workspace


QUESTIONS = {
    "U15": "Đối chiếu căn cứ liên hệ giữa cảnh báo và hoạt động web. Giữ riêng nguồn và phạm vi danh tính. "
           "Nêu giới hạn của bằng chứng liên hệ.",
    "H01": "Giải thích căn cứ tương quan SSH–Audit, ý nghĩa của bản ghi USER_ACCT trong bằng chứng "
           "và giới hạn xác minh cùng phiên đăng nhập.",
    "H02": "Tổng hợp đường dẫn vật lý từ cảnh báo qua danh tính IP theo phạm vi đến luồng mạng. "
           "Giải thích giá trị và giới hạn của quan hệ đó.",
    "restricted": "Giải thích có thể kết luận gì từ các lần xác thực và đường dẫn đã quan sát trong "
                  "phạm vi được cấp, và còn thiếu gì để đối chiếu danh tính.",
}
FIXTURE = {"U15": "U15", "H01": "H01", "H02": "H02", "restricted": "partial_count"}
TIME_CASE = {"U15": "U15", "H01": "H01", "H02": "H02", "restricted": "U26"}


def walk(value):
    if isinstance(value, dict):
        yield value
        for item in value.values():
            yield from walk(item)
    elif isinstance(value, list):
        for item in value:
            yield from walk(item)


def preflight(before, projection, payload, encoded):
    ctx = before["context"]
    permitted_sources = ([ctx["selected_source_id"]] if ctx.get("selected_source_id") else
                         ctx.get("allowed_source_ids", []))
    blocked = []
    # The saved public projection is already reader-verified. Recheck its Event boundary.
    for node in before["graph"]["events"]:
        props = node["props"]
        if (props.get("environment_id") != ctx["environment_id"]
                or ((ctx.get("selected_source_id") or not ctx.get("allow_all_sources"))
                    and props.get("source_id") not in permitted_sources)
                or not set(projection["authority"]["scopes"]).intersection(
                    props.get(key) for key in ("host_scope", "sensor_scope", "account_observation_scope"))):
            blocked.append("Event outside recorded authority")
            break
        stamp = props.get("record_time_ms")
        if stamp is not None and not (projection["authority"].get("start_ms", 0) <= stamp
                                      <= projection["authority"].get("end_ms", 2**53-1)):
            blocked.append("Event outside recorded trusted time")
            break
    refs = {citation["code"] for citation in before["response"]["citations"]}
    if not payload["sample"] or not payload["sample"].keys() <= refs or len(encoded.encode()) > 12000:
        blocked.append("Missing citation or invalid sample budget")
    if payload["time"] != {key: projection["authority"][key] for key in ("start_ms", "end_ms")
                           if key in projection["authority"]}:
        blocked.append("Trusted time mismatch")
    if re.search(r'"(?:archive_grants|raw_payload|payload_sha256|projection_fingerprint|record_id|source_id)"',
                 encoded) or re.search(r"\b[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\b", encoded, re.I):
        blocked.append("Technical identifier or forbidden field in sample")
    nodes = list(walk(payload["sample"]))
    aliases = Counter(n["entity"] for n in nodes if "scope_eligible" in n and "entity" in n)
    for n in nodes:
        if n.get("source") is not None and not re.fullmatch(r"source-\d+", n["source"]):
            blocked.append("Unmasked source")
        if n.get("scope") is not None and not re.fullmatch(r"scope-\d+", n["scope"]):
            blocked.append("Unmasked scope")
        if n.get("scope_eligible") is False and (
                n.get("scope") or n.get("identity_value") or aliases[n.get("entity")] > 1):
            blocked.append("Ineligible entity alias reveals equality across evidence")
    for atom in payload["sample"].values():
        fact = atom["fact"]
        if atom["kind"] == "physical_path" and not (fact.get("role") and fact["events"] and fact["entity"]):
            blocked.append("Incomplete physical path")
        if atom["kind"] == "pair" and not all(fact.get(key) for key in ("seed", "match", "rule", "outcome", "reason")):
            blocked.append("Incomplete canonical pair")
    return list(dict.fromkeys(blocked))


def serialize(frozen, mode):
    with (patch("soc_graphrag.modules.graphrag.workspace.run", return_value=frozen),
          patch("soc_graphrag.modules.graphrag.workspace.grant", return_value="fixture")):
        return workspace(None, SimpleNamespace(mode=mode), client=object())["response"]


def main(live, final=False):
    fixtures = load_fixtures()
    prereg = json.loads((DATA / "quality02d-preregistered.json").read_text(encoding="utf-8"))
    for name in ("quality02d-panel-attempts.jsonl", "quality02d-targeted-attempts.jsonl"):
        assert traces(name)[-1]["snapshot_after"] == prereg["snapshot"]
    if final:
        contract = json.loads((DATA / "quality03d-synthesis-contract-replay.json").read_text(encoding="utf-8"))["after"]
        expected = contract["instruction"].replace(
            "those values. Keep IDs and",
            "those values. Refer to\nthe endpoints as members of the pair without stating a record count. Keep IDs and", 1)
        assert expected == SYSTEM and contract["schema"] == SCHEMA
        local = json.loads((DATA / "quality03d-final-synthesis-regression.json").read_text(encoding="utf-8"))
        assert local["instruction"] == SYSTEM and local["schema"] == SCHEMA
        for case in ("incorrect_record_count_en", "incorrect_record_count_vi"):
            assert local["trials"][case]["error"] == "ANALYSIS_NUMERIC_CLAIM"
        restricted = local["trials"]["restricted"]["payload"]["sample"]
        paths = [atom["fact"] for atom in restricted.values() if atom["kind"] == "physical_path"]
        assert len(paths) == 3 and all(path["entity"] == {"scope_eligible": False} for path in paths)
    else:
        frozen_validation = json.loads((DATA / "quality03c-frozen-synthesis.json").read_text(encoding="utf-8"))
        assert frozen_validation["instruction"] == SYSTEM and frozen_validation["schema"] == SCHEMA
    prepared = {}
    for case, question in QUESTIONS.items():
        before = fixtures[FIXTURE[case]]
        frozen = frozen_result(before)
        projection = frozen["projection"]
        time_bounds = prereg["panel"][TIME_CASE[case]].get("time") or {}
        projection["authority"].update({k: v for k, v in time_bounds.items() if v is not None})
        payload, encoded = synthesis_payload(question, projection, 12000)
        blocked = preflight(before, projection, payload, encoded)
        if final and any(n.get("scope_eligible") is False and n != {"scope_eligible": False}
                         for n in walk(payload["sample"])):
            blocked.append("Restricted endpoint contains identity metadata")
        baseline = serialize(frozen, before["response"]["mode"])
        prepared[case] = (before, frozen, encoded, blocked, baseline)

    pagination = fixtures["pagination"]
    control = serialize(frozen_result(pagination), pagination["response"]["mode"])
    if final:
        _, redacted = synthesis_payload("password=synthetic-redaction-test", prepared["U15"][1]["projection"], 12000)
        assert "synthetic-redaction-test" not in redacted and "password=***" in redacted
    preflight_receipt = {
        "snapshot": prereg["snapshot"], "instruction_sha256": hashlib.sha256(SYSTEM.encode()).hexdigest(),
        "schema_sha256": hashlib.sha256(json.dumps(SCHEMA, sort_keys=True, separators=(",", ":")).encode()).hexdigest(),
        "negative_control": control["answer"],
        "cases": {case: {"blocked": fields[3], "bytes": len(fields[2].encode()),
                         "payload_sha256": hashlib.sha256(fields[2].encode()).hexdigest(),
                         "coverage": json.loads(fields[2])["coverage"], "sampled": json.loads(fields[2])["sampled"]}
                  for case, fields in prepared.items()},
    }
    receipt = DATA / ("quality03d-final-preflight.json" if final else "quality03d-preflight.json")
    if not live:
        receipt.write_text(json.dumps(preflight_receipt, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps({case: fields[3] for case, fields in prepared.items()}))
        return
    assert json.loads(receipt.read_text(encoding="utf-8")) == preflight_receipt
    settings = configured()
    output = "quality03d-final-live-synthesis.jsonl" if final else "quality03d-live-synthesis.jsonl"
    with (DATA / output).open("x", encoding="utf-8") as out:
        def save(record):
            print(json.dumps(record, ensure_ascii=False), file=out, flush=True)

        save({"preflight": preflight_receipt})
        for case, (before, frozen, encoded, blocked, baseline) in prepared.items():
            if blocked:
                save({"case": case, "blocked": blocked, "deterministic_answer": baseline["answer"], "calls": []})
                continue
            transport = httpx.HTTPTransport(trust_env=False)
            captured = {}

            class CaptureWire(httpx.BaseTransport):
                def handle_request(self, request):
                    body = json.loads(request.content)
                    assert body["input"] == encoded and body["instructions"] == SYSTEM
                    assert body["text"]["format"]["schema"] == SCHEMA and body["store"] is False
                    assert body["model"] == "deepseek-flash" and body["reasoning"] == {"effort": "high"}
                    assert body["max_output_tokens"] == 8192
                    captured["payload"] = body
                    save({"case": case, "actual_provider_payload": body})
                    return transport.handle_request(request)

                def close(self):
                    transport.close()

            provider = ObservedClient(settings, "D", transport=CaptureWire())

            class CaptureOutput:
                def generate(self, *_args):
                    result = provider.generate(*_args)
                    captured["raw_output"] = result.text
                    return result

            started = time.monotonic()
            synthesize(QUESTIONS[case], frozen["projection"], CaptureOutput())
            actual = serialize(frozen, before["response"]["mode"])
            assert baseline["coverage"] == actual["coverage"] and baseline["citations"] == actual["citations"]
            save({"case": case, "raw_model_output": captured.get("raw_output"), "calls": provider.calls,
                  "deterministic_answer": baseline["answer"], "final_answer": actual["answer"],
                  "generation": actual["generation"], "elapsed_ms": round((time.monotonic() - started) * 1000)})
            if len(provider.calls) != 1 or "payload" not in captured:
                break
            call = provider.calls[0]
            if ((call.get("diagnostic") or {}).get("http_status") in (400, 422)
                    or call.get("error") in ("AUTHENTICATION", "RATE_LIMIT")):
                break
            time.sleep(5)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--confirm-live", action="store_true")
    parser.add_argument("--final", action="store_true")
    args = parser.parse_args()
    main(args.confirm_live, final=args.final)
