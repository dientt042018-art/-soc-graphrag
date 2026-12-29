"""Local-only analysis of REDESIGN.07. These are not QUALITY.01 live results."""

import hashlib
import json
from collections import Counter
from pathlib import Path

DATA = Path("data")
CAUSES = {
    "U07": ("MISSING_SEED_DISCOVERY", "Chưa tìm alert seed để kiểm tra cặp."),
    "U08": ("RESPONSE_SYNTHESIS_GAP", "Chưa nhóm các alert có cùng flow."),
    "U09": ("UNSUPPORTED_CAPABILITY_SELECTION", "Từ chối DNS–flow dù có quy tắc; chưa xác minh tập seed rỗng."),
    "U12": ("MISSING_SEED_DISCOVERY", "Correlate tham chiếu seed chưa được tìm."),
    "U13": ("RESPONSE_SYNTHESIS_GAP", "Có cặp nhưng chưa diễn giải hoạt động và giới hạn suy luận."),
    "U17": ("RESPONSE_SYNTHESIS_GAP", "Có HTTP và Audit riêng, thiếu đối chiếu và giới hạn."),
    "U19": ("RESPONSE_SYNTHESIS_GAP", "Có cặp DNS–flow, thiếu tổng hợp mức xác minh."),
    "U32": ("MISSING_SEED_DISCOVERY", "Hỏi seed dù có thể tìm SSH trong scope."),
}
REFERENCE = {
    "U10": ("WRONG_OPERATION", "B chọn grouped exists và bị GROUPED_EXISTS; A đếm nhóm đúng."),
    "U15": ("UNSUPPORTED_CAPABILITY_SELECTION", "B chọn entity không được hỗ trợ và không trả hoạt động cần đối chiếu."),
    "U27": ("ENTITY_LOOKUP_UNRESOLVED", "B lookup rỗng trái oracle; chưa phân biệt lỗi filter, identity và reader."),
    "U32": ("MISSING_SEED_DISCOVERY", "A yêu cầu seed dù scope cho phép tìm kiếm."),
}
GROUPS = {
    "Event retrieval": "02 03 05 11 14 16 17 21 22 23 24 25 29 30 31 34 35 38 39 43 44",
    "Entity retrieval": "15 28 37 40",
    "Aggregation": "01 04 10 21 22 24 30",
    "Relationship traversal": "15 28 37 40",
    "Canonical correlation": "06 07 08 09 12 13 18 19 20 26 27 32 33 36",
    "Multi-hop": "06 07 08 09 12 13 15 18 19 20 26 27 32 33 36 37 40",
    "Cross-source analysis": "15 16 17 25 26 27 32 33 34 35 36 38 39",
    "Scoped identity": "22 23 25 26 27 28 31 33 34 35 36 37 38 40 44",
    "Investigation": "13 14 15 16 17 19 20 26 27 32 33 34 35 36 37 38 39 40",
    "Clarification / unsupported": "41 42 45 46 47 48 49 50",
}


def read_lines(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def main():
    cases = {r["case_id"]: r for r in json.loads(
        (DATA / "simp01b/adjudication.json").read_text(encoding="utf-8-sig"))}
    raw = {(r["case_id"], r["arm"]): r for r in read_lines(DATA / "redesign07-ab.jsonl") if "case_id" in r}
    reviewed = {(r["case_id"], r["arm"]): r for r in read_lines(DATA / "redesign07-adjudicated.jsonl")}
    rows = []
    for cid, case in sorted(cases.items()):
        source, review = raw[cid, "initial"], reviewed[cid, "initial"]
        result = source.get("result", {})
        response = result.get("response") or {}
        experiment = result.get("experiment") or {}
        verdict = review["verdict"]
        cause, missing = (("PROVIDER", "Không có dữ kiện để đánh giá.") if verdict == "RUNTIME_ERROR"
                          else CAUSES.get(cid, ("NONE", "Không ghi nhận thiếu sót trọng yếu.")))
        rows.append({
            "case_id": cid, "provenance": "REDESIGN.07 initial; historical only",
            "question": case["workspace_request"]["question"], "expected_intent": case["expected_semantics"],
            "request_context": {k: v for k, v in case["workspace_request"].items() if k != "question"},
            "verdict": verdict, "root_cause": cause, "missing": missing,
            "provider_diagnostics": result.get("diagnostics") if cause == "PROVIDER" else None,
            "operations": experiment.get("operations"), "authority": result.get("context"),
            "effective_filters": [o.get("criteria") for o in response.get("objective_results", [])],
            "retrieval_results": response.get("objective_results"), "coverage": response.get("coverage"),
            "actual_answer": response.get("answer"), "review": review["review"],
            "citation_support": review.get("assessment", {}).get("citation_support"),
            "evidence_correct": True if verdict in ("CORRECT", "PARTIAL") else None,
            "useful_substantive": verdict in ("CORRECT", "PARTIAL"),
        })
    with (DATA / "quality01-historical-review.jsonl").open("w", encoding="utf-8") as out:
        for row in rows:
            print(json.dumps(row, ensure_ascii=False), file=out)
    by_id = {r["case_id"]: r for r in rows}
    scorecard = {}
    for group, numbers in GROUPS.items():
        group_rows = [by_id["U" + n] for n in numbers.split()]
        scorecard[group] = {"scheduled": len(group_rows),
                            "scored": sum(r["verdict"] != "RUNTIME_ERROR" for r in group_rows),
                            "verdicts": dict(Counter(r["verdict"] for r in group_rows))}
    references = {cid: {"cause": cause, "note": note,
                        "historical_B_verdict": reviewed[cid, "supplementary"]["verdict"]}
                  for cid, (cause, note) in REFERENCE.items()}
    report = {"provenance": "Historical REDESIGN.07 initial only; groups overlap",
              "verdicts": dict(Counter(r["verdict"] for r in rows)),
              "causes": dict(Counter(r["root_cause"] for r in rows)),
              "groups": scorecard, "reference_B": references}
    (DATA / "quality01-historical-scorecard.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=True, indent=2))
    paths = [Path("backend/src/soc_graphrag/api/graphrag.py"),
             *sorted(Path("backend/src/soc_graphrag/modules/knowledge_graph").glob("*retrieval*v21.py")),
             Path("backend/src/soc_graphrag/modules/knowledge_graph/retrieval_rules_v21.py"),
             DATA / "simp01b/adjudication.json", DATA / "simp01b/ground-truth.json"]
    hashes = {p.as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in paths}
    (DATA / "quality01-input-hashes.json").write_text(json.dumps(hashes, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
