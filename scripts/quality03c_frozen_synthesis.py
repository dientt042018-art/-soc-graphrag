"""Exercise optional synthesis and Workspace fallback over saved projections."""
import argparse
import json
from types import SimpleNamespace
from unittest.mock import patch

from quality03b_frozen_responses import DATA, frozen_result, load_fixtures
from soc_graphrag.infrastructure.llm import ErrorCode, LLMError, StructuredResponse
from soc_graphrag.modules.graphrag.response_generation.generation import (
    SCHEMA, SYSTEM, synthesize, synthesis_payload, validate_observations,
)
from soc_graphrag.modules.graphrag.workspace import workspace


def observation(text, *citations, kind="observation"):
    return {"kind": kind, "text": text, "citations": list(citations)}


def code(payload, kind, predicate=lambda _fact: True):
    return next(ref for ref, item in payload["sample"].items()
                if item["kind"] == kind and predicate(item["fact"]))


def main(output="quality03c-frozen-synthesis.json"):
    fixtures = load_fixtures()
    registered = json.loads((DATA / "quality02d-preregistered.json").read_text(encoding="utf-8"))
    questions = {case: registered["panel"][case]["question"] for case in ("U15", "H01", "H02")}
    corpus = json.loads((DATA / "simp01b/adjudication.json").read_text(encoding="utf-8-sig"))
    originals = {row["case_id"]: row["workspace_request"]["question"] for row in corpus}
    questions.update(pagination=originals["U43"], partial_count=originals["U26"])
    trials = {}

    def simulate(document, request):
        with (patch("soc_graphrag.modules.graphrag.workspace.run", return_value=document),
              patch("soc_graphrag.modules.graphrag.workspace.grant", return_value="fixture")):
            return workspace(None, request, client=object())

    def trial(name, case, build, expected=None, budget=12000):
        request = SimpleNamespace(mode=fixtures[case]["response"]["mode"], question=questions[case])
        frozen = frozen_result(fixtures[case])
        projection = frozen["projection"]
        baseline = simulate(frozen, request)
        before = json.dumps(projection["sections"], ensure_ascii=False)
        provider = {}

        class Scripted:
            def generate(self, system, text, schema):
                assert system == SYSTEM and schema == SCHEMA
                assert len(text.encode()) <= budget
                assert all(key not in text for key in ('"archive_grants"', '"payload_sha256"',
                                                       '"projection_fingerprint"', '"record_id"', '"source_id"'))
                payload = json.loads(text)
                provider["payload"] = payload
                proposed = build(payload)
                provider["scripted_output"] = proposed
                if proposed is None:
                    raise LLMError(ErrorCode.API_FAILURE)
                return StructuredResponse(json.dumps({"observations": proposed}, ensure_ascii=False))

        synthesize(request.question, projection, Scripted(), budget)
        assert projection.get("analysis_error") == expected
        assert json.dumps(projection["sections"], ensure_ascii=False) == before
        actual = simulate(frozen, request)
        for key in ("evidence", "graph", "stages", "evidence_limited"):
            assert baseline[key] == actual[key]
        for key in ("coverage", "citations", "objective_results", "status"):
            assert baseline["response"][key] == actual["response"][key]
        assert (baseline["response"]["answer"] == actual["response"]["answer"]) == bool(expected)
        trials[name] = {**provider, "error": expected, "baseline": baseline["response"]["answer"],
                        "answer": actual["response"]["answer"], "generation": actual["response"]["generation"]}

    def cross_source(payload):
        alert = code(payload, "event", lambda x: x.get("source_event_type") == "alert")
        http = code(payload, "event", lambda x: x.get("source_event_type") == "http_request")
        assert payload["sample"][alert]["fact"]["source"] != payload["sample"][http]["fact"]["source"]
        return [observation("Cảnh báo và yêu cầu web đến từ các nguồn riêng. "
                            "Cần đối chiếu thêm dấu vết kết nối trước khi gắn chúng với cùng hoạt động.",
                            alert, http, kind="assessment")]

    trial("cross_source", "U15", cross_source)
    trial("canonical_pair", "H01", lambda p: [observation(
        "Rule SSH–Audit hỗ trợ một ứng viên liên hệ. Cần thêm dấu vết phiên để xác minh.",
        code(p, "pair"), kind="canonical_correlation")])
    trial("physical_path", "H02", lambda p: [observation(
        "Cạnh nguồn IP liên kết cảnh báo với danh tính quan sát trong phạm vi đã chọn.",
        code(p, "physical_path"))])
    trial("pagination", "pagination", lambda p: [observation(
        "Danh sách đang hiển thị theo trang. Có thể xem trang tiếp theo để đối chiếu chi tiết.",
        code(p, "aggregate"))])
    trial("restricted", "partial_count", lambda p: [observation(
        "Dữ liệu cho thấy có lần đăng nhập được ghi nhận. Phần danh tính còn giới hạn theo quyền truy cập.",
        code(p, "event"))])
    restricted = trials["restricted"]["payload"]["sample"]
    restricted_paths = [item["fact"] for item in restricted.values() if item["kind"] == "physical_path"]
    assert restricted_paths and all(path["entity"] == {"scope_eligible": False} for path in restricted_paths)
    canonical = trials["canonical_pair"]["payload"]["sample"]
    pairs = [item["fact"] for item in canonical.values() if item["kind"] == "pair"]
    assert len(pairs) == 3 and all(pair["seed"]["event"] and pair["match"]["event"] and pair["reason"]
                                  for pair in pairs)
    physical = trials["physical_path"]["payload"]["sample"]
    endpoints = {item["fact"]["entity"]["entity"] for item in physical.values()
                 if item["kind"] == "physical_path"}
    expanded = [item["fact"] for item in physical.values() if item["kind"] == "event"
                and item["fact"].get("source_event_type") == "flow"]
    assert len(expanded) == 5 and all(fact["relationship"]["role"] == "SOURCE_IP"
                                     and fact["relationship"]["seed"]["entity"] in endpoints for fact in expanded)
    trial("incorrect_exact", "pagination", lambda p: [observation(
        "Có chính xác 73 bản ghi.", code(p, "aggregate"))], "ANALYSIS_NUMERIC_CLAIM")
    trial("incorrect_record_count_en", "pagination", lambda p: [observation(
        "There are seventy-three records.", code(p, "aggregate"))], "ANALYSIS_NUMERIC_CLAIM")
    trial("incorrect_record_count_vi", "pagination", lambda p: [observation(
        "Có bảy mươi ba bản ghi.", code(p, "aggregate"))], "ANALYSIS_NUMERIC_CLAIM")
    trial("incorrect_observed", "partial_count", lambda p: [observation(
        "Observations found three identities.", code(p, "aggregate"))], "ANALYSIS_NUMERIC_CLAIM")
    trial("missing_reference", "H01", lambda _p: [observation("No citation.")], "ANALYSIS_MISSING_CITATION")
    trial("unknown_reference", "H01", lambda _p: [observation("Unknown citation.", "E999")],
          "ANALYSIS_UNKNOWN_CITATION")
    trial("physical_as_canonical", "H02", lambda p: [observation(
        "This is a canonical match.", code(p, "physical_path"), kind="canonical_correlation")], "ANALYSIS_EVIDENCE_KIND")
    trial("same_session", "H01", lambda p: [observation(
        "This proves the same login session.", code(p, "pair"), kind="canonical_correlation")], "ANALYSIS_OVERCLAIM")
    trial("shared_value_as_identity", "U15", lambda p: [observation(
        "The shared IP confirms the same scoped identity.", code(p, "entity"))], "ANALYSIS_OVERCLAIM")
    trial("partial_as_complete", "pagination", lambda p: [observation(
        "All events were reviewed.", code(p, "aggregate"))], "ANALYSIS_OVERCLAIM")
    trial("assessment_aggregate_only", "pagination", lambda p: [observation(
        "The activity warrants escalation.", code(p, "aggregate"), kind="assessment")], "ANALYSIS_EVIDENCE_KIND")
    full, _ = synthesis_payload(questions["H02"], frozen_result(fixtures["H02"])["projection"], 12000)
    for budget in range(1500, 8000, 250):
        reduced, _ = synthesis_payload(questions["H02"], frozen_result(fixtures["H02"])["projection"], budget)
        dropped = sorted(full["sample"].keys() - reduced["sample"].keys())
        if reduced["sample"] and dropped:
            break
    else:
        raise AssertionError("Sampling fixture did not exercise a missing citation")
    assert reduced["sampled"]
    trial("omitted_reference", "H02", lambda _p: [observation("Removed by sampling.", dropped[0])],
          "ANALYSIS_UNKNOWN_CITATION", budget)
    trial("sample_as_complete", "H02", lambda p: [observation(
        "All events were reviewed.", next(iter(p["sample"])))], "ANALYSIS_OVERCLAIM", budget)
    trial("provider_failure", "H01", lambda _p: None, "API_FAILURE")
    trial("context_limit", "H01", lambda _p: [], "CONTEXT_LIMIT", 1)
    # A syntactically grounded claim can still be unsupported by the cited fact.
    unproven = observation("The source belongs to the finance team.", code(full, "event"))
    error, _ = validate_observations({"observations": [unproven]}, full)
    assert error is None
    (DATA / output).write_text(json.dumps({
        "instruction": SYSTEM, "schema": SCHEMA, "trials": trials,
        "semantic_limit": {"claim": unproven, "validator_error": error, "unsupported_by_evidence": True},
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"{len(trials)} frozen synthesis trials verified")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", default="quality03c-frozen-synthesis.json")
    main(parser.parse_args().output)
