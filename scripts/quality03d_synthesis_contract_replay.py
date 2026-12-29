"""Replay all saved live claims without calling a provider."""
import hashlib
import json

from quality03b_frozen_responses import DATA, frozen_result, load_fixtures
from quality03d_live_synthesis import FIXTURE, QUESTIONS, serialize
from soc_graphrag.infrastructure.llm import StructuredResponse
from soc_graphrag.modules.graphrag.response_generation.generation import (
    SCHEMA, SYSTEM, synthesis_payload, synthesize, validate_observations,
)


def main():
    source = DATA / "quality03d-live-synthesis.jsonl"
    original = source.read_bytes()
    rows = [json.loads(line) for line in original.decode().splitlines()]
    old_payloads = {r["case"]: json.loads(r["actual_provider_payload"]["input"])
                    for r in rows if "actual_provider_payload" in r}
    old_contract = json.loads((DATA / "quality03c-frozen-synthesis.json").read_text(encoding="utf-8"))
    judgment = json.loads((DATA / "quality03d-claim-adjudication.json").read_text(encoding="utf-8"))
    context = {(row["case"], row["claim"]): row for row in judgment}
    fixtures = load_fixtures()
    replays = {}

    for row in rows:
        if not row.get("raw_model_output"):
            continue
        case = row["case"]
        original_claims = json.loads(row["raw_model_output"])["observations"]
        repaired = [dict(item) for item in original_claims]
        if case == "U15":
            repaired[3]["kind"] = "observation"
            repaired[3]["text"] = ("Các bản ghi web trong mẫu xuất hiện gần thời điểm cảnh báo. "
                                   "Sự tương cận này chưa đủ để xác lập cùng phiên, cùng tác nhân hay nhân quả.")
            repaired[5]["text"] = ("Mẫu hỗ trợ đối chiếu giá trị IP và thời điểm. Cần bằng chứng nối "
                                   "hai nguồn trước khi quy các quan sát cho cùng hoạt động.")
        elif case == "H01":
            repaired[0]["kind"] = "canonical_correlation"
            repaired[3]["text"] = ("Rule đã xác minh PID khớp, nhưng cần dấu vết phiên hoặc TTY "
                                   "để xác định hai bản ghi có thuộc cùng phiên đăng nhập hay không.")
        elif case == "H02":
            repaired[1]["kind"] = "observation"
        frozen = frozen_result(fixtures[FIXTURE[case]])
        output = frozen["projection"]
        output["authority"].update(old_payloads[case]["time"])
        payload, _ = synthesis_payload(old_payloads[case]["question"], output, 12000)
        mode = fixtures[FIXTURE[case]]["response"]["mode"]
        baseline = serialize(frozen, mode)
        assert baseline["answer"] == row["deterministic_answer"]
        audited = []
        for index, (before, after) in enumerate(zip(original_claims, repaired, strict=True), 1):
            old = context[(case, index)]
            error, _ = validate_observations({"observations": [after]}, payload)
            assert error is None, (case, index, error)
            audited.append({"original": before, "corrected": after,
                            "original_validator_error": old["single_claim_validator_error"],
                            "original_semantic_rating": old["rating"], "corrected_validator_error": error})

        class Scripted:
            def generate(self, instruction, text, schema):
                assert instruction == SYSTEM and schema == SCHEMA and json.loads(text) == payload
                return StructuredResponse(json.dumps({"observations": repaired}, ensure_ascii=False))

        synthesize(old_payloads[case]["question"], output, Scripted())
        assert not output.get("analysis_error") and len(output["observations"]) == len(repaired)
        actual = serialize(frozen, mode)
        assert actual["answer"].startswith(baseline["answer"] + "\n\n")
        assert actual["coverage"] == baseline["coverage"] and actual["citations"] == baseline["citations"]
        replays[case] = {"claims": audited, "deterministic_answer": baseline["answer"],
                         "answer": actual["answer"], "generation": actual["generation"]}

    restricted = frozen_result(fixtures["partial_count"])["projection"]
    new_payload, _ = synthesis_payload(QUESTIONS["restricted"], restricted, 12000)
    before = old_contract["trials"]["restricted"]["payload"]
    before_paths = {ref: atom["fact"] for ref, atom in before["sample"].items() if atom["kind"] == "physical_path"}
    after_paths = {ref: atom["fact"] for ref, atom in new_payload["sample"].items() if atom["kind"] == "physical_path"}
    assert before_paths.keys() == after_paths.keys() and len(after_paths) == 3
    assert len({path["entity"]["entity"] for path in before_paths.values()}) == 1
    for ref, path in after_paths.items():
        assert path["entity"] == {"scope_eligible": False}
        assert path["events"] == before_paths[ref]["events"]
    assert sum(len(result["claims"]) for result in replays.values()) == 18
    assert original == source.read_bytes()
    (DATA / "quality03d-synthesis-contract-replay.json").write_text(json.dumps({
        "original_trace_sha256": hashlib.sha256(original).hexdigest(),
        "before": {"instruction": old_contract["instruction"], "schema": old_contract["schema"]},
        "after": {"instruction": SYSTEM, "schema": SCHEMA},
        "restricted_before": before_paths, "restricted_after": after_paths, "replays": replays,
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    print("18 saved claims replayed. Three Restricted paths retain Events and omit restricted identity aliases.")


if __name__ == "__main__":
    main()
