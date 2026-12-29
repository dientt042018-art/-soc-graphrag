"""Local review of the fixed QUALITY.01B attempts. No provider calls."""

import glob
import json
from collections import Counter
from pathlib import Path

from quality01_historical import GROUPS

DATA = Path("data")
DOCS = Path("docs")

# Manual review of the visible answer and its published evidence.
REVIEWS = """\
C|Đếm đúng 6 alert.
C|Đúng 3 alert, IP và cửa sổ trusted.
C|Có 5 flow đúng IP và cửa sổ.
R|Timeout transport, chưa có câu trả lời.
C|41 HTTP đúng IP và cửa sổ, có thời gian từng bản ghi.
C|Có ba cặp alert–flow với lý do khớp EC.01.
R|Timeout transport, chưa có kết quả.
P|Có cặp EC.01 nhưng chưa tổng hợp các alert dùng chung flow.
P|Không tìm thấy DNS; chưa giải thích rõ việc không có seed để đối chiếu.
P|Có nhóm flow 26 nhưng còn alert 6 và DNS 5; chưa giới hạn rõ hoạt động mạng theo ý định.
C|Không có HTTP khớp IP trong cửa sổ.
P|Có ba cặp EC.01 nhưng thiếu giải thích mức xác minh và giới hạn.
P|Có alert và cặp flow; thiếu kết luận có căn cứ về dấu hiệu dò quét.
P|Có 41 HTTP theo thời gian; thiếu phân tích hoạt động cần điều tra.
R|Timeout transport, chưa có kết quả.
C|Hai phép exists độc lập đều có dữ liệu, 41 HTTP và 4 Audit.
P|Có HTTP và ba loại Audit; thiếu đối chiếu và giới hạn về tính trái phép.
P|Có cặp nhưng chưa nhóm theo Flow ID để kết luận trùng.
P|Có DNS và cặp EC.02; thiếu tổng hợp mức xác minh và phần chưa xác minh.
R|Provider trả incomplete.
C|Đếm đúng 29 SSH thành công.
C|Đếm đúng 3 SSH của jhall.
C|Có 3 SSH đúng tài khoản và cửa sổ.
C|Đếm đúng 3 Auth thất bại.
I|EntitySearch jhall rỗng; chưa kiểm tra hai tập SSH và Audit.
P|Có ba SSH và cặp EC.03-O; chỉ tìm thêm user_auth, thiếu đối chiếu các subtype khác.
R|Provider trả incomplete.
R|Provider trả incomplete.
C|Exists có 3 Auth thất bại trong cửa sổ.
C|Đếm đúng 7 user_acct thành công.
I|EntitySearch jhall rỗng; chưa trả IP từ sự kiện SSH.
P|Có cặp EC.03-O nhưng thiếu giải thích vì sao chưa xác minh cùng phiên.
R|Timeout transport.
R|Provider trả incomplete.
R|Provider trả incomplete.
R|Provider trả incomplete.
R|Provider trả incomplete.
R|Timeout transport.
P|Có SSH thành công và Auth thất bại; thiếu diễn giải phân biệt hai loại.
R|Timeout transport.
J|Yêu cầu mốc thời gian và múi giờ chưa xác định.
R|Timeout transport, chưa kiểm chứng xử lý seed thiếu.
P|Chỉ trả 50 trong 72 HTTP, báo giới hạn trang.
C|Trả 15 bản ghi lớp Authentication của jhall.
J|Yêu cầu lịch ca hoặc mốc bắt đầu ca, không tự suy diễn.
J|Nêu rõ thiếu cấu hình luật IDS gốc; có đọc thêm alert.
R|Provider trả incomplete.
R|Provider trả incomplete.
J|Nêu rõ không có khả năng tra cứu CTI trực tuyến.
J|Nêu rõ thao tác chặn ngoài khả năng truy vấn.
"""
LABELS = dict(C="CORRECT", P="PARTIAL", I="INCORRECT", R="RUNTIME_ERROR",
              J="JUSTIFIED_LIMITATION", U="UNNECESSARY_REFUSAL")
CAUSES = {
    "U08": "RESPONSE_SYNTHESIS_GAP", "U09": "RESPONSE_SYNTHESIS_GAP",
    "U10": "SEMANTIC_FILTER_REVIEW", "U12": "RESPONSE_SYNTHESIS_GAP",
    "U13": "RESPONSE_SYNTHESIS_GAP", "U14": "RESPONSE_SYNTHESIS_GAP",
    "U17": "RESPONSE_SYNTHESIS_GAP", "U18": "RESPONSE_SYNTHESIS_GAP",
    "U19": "RESPONSE_SYNTHESIS_GAP", "U25": "MISSING_SEED_DISCOVERY",
    "U26": "RETRIEVAL_COVERAGE_REVIEW", "U31": "MISSING_SEED_DISCOVERY",
    "U32": "RESPONSE_SYNTHESIS_GAP", "U39": "RESPONSE_SYNTHESIS_GAP",
    "U43": "PAGE_COVERAGE",
}


def main():
    paths = sorted(glob.glob(str(DATA / "deepseek01b-baseline*.jsonl")))
    rows = [r for p in paths for line in Path(p).read_text(encoding="utf-8").splitlines()
            if "case_id" in (r := json.loads(line))]
    attempts = {r["case_id"]: r for r in rows}
    assert len(rows) == len(attempts) == 50
    gold = {r["case_id"]: r for r in json.loads(
        (DATA / "simp01b/adjudication.json").read_text(encoding="utf-8-sig"))}
    historical = {r["case_id"]: r for line in
                  (DATA / "quality01-historical-review.jsonl").read_text(encoding="utf-8").splitlines()
                  if (r := json.loads(line))}
    reviews = [line.split("|", 1) for line in REVIEWS.strip().splitlines()]
    assert len(reviews) == 50
    records = []
    for i, (label, note) in enumerate(reviews, 1):
        cid = f"U{i:02}"
        r, g = attempts[cid], gold[cid]
        result = r.get("result") or {}
        response = result.get("response") or {}
        calls = r.get("calls", [])
        errors = [c["error"] for c in calls if c.get("error")]
        assert bool(errors) == (label == "R")
        records.append({
            "case_id": cid, "question": g["workspace_request"]["question"],
            "expected_semantics": g["expected_semantics"], "expected_counts": g["expected_candidate_counts"],
            "verdict": LABELS[label], "review": note,
            "root_cause": "PROVIDER" if errors else CAUSES.get(cid, "NONE"),
            "provider_errors": errors, "operations": (result.get("experiment") or {}).get("operations"),
            "effective_results": response.get("objective_results"), "coverage": response.get("coverage"),
            "actual_answer": response.get("answer"), "citations": response.get("citations"),
            "findings": response.get("findings"), "assessments": response.get("assessments"),
            "calls": calls, "gemini_historical_verdict": historical[cid]["verdict"],
        })
    with (DATA / "deepseek01b-adjudication.jsonl").open("w", encoding="utf-8") as out:
        for r in records:
            print(json.dumps(r, ensure_ascii=False), file=out)
    lines = ["# QUALITY.01B — Case results", "",
             "Chấm thủ công câu trả lời và bảng bằng chứng hiển thị. Các operation, filter, citation và câu trả lời đầy đủ nằm trong `data/deepseek01b-adjudication.jsonl` (cục bộ).",
             "", "| Case | DeepSeek | Gemini lịch sử | Đối chứng |", "| --- | --- | --- | --- |"]
    for r in records:
        lines.append(f"| {r['case_id']} | {r['verdict']} | {r['gemini_historical_verdict']} | {r['review']} |")
    (DOCS / "quality01b_case_results.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    groups = {}
    for name, ids in GROUPS.items():
        groups[name] = dict(Counter(records[int(n)-1]["verdict"] for n in ids.split()))
    calls = [c for r in records for c in r["calls"]]
    summary = {
        "verdicts": dict(Counter(r["verdict"] for r in records)),
        "provider_errors": dict(Counter(e for r in records for e in r["provider_errors"])),
        "groups": groups,
        "paired": [{"case_id": r["case_id"], "deepseek": r["verdict"],
                    "gemini": r["gemini_historical_verdict"]} for r in records
                   if r["verdict"] != "RUNTIME_ERROR" and r["gemini_historical_verdict"] != "RUNTIME_ERROR"],
        "usage": {k: sum((c.get("usage") or {}).get(k) or 0 for c in calls)
                  for k in ("input_tokens", "cached_input_tokens", "output_tokens", "reasoning_tokens", "total_tokens")},
        "latency_ms": sum(c["elapsed_ms"] for c in calls),
        "cost_bounds_usd": {k: sum((c.get("published_price_estimate") or {}).get(k) or 0 for c in calls)
                            for k in ("usd_off_peak_lower", "usd_peak_upper")},
        "usage_observed_calls": sum((c.get("usage") or {}).get("input_tokens") is not None for c in calls),
    }
    (DATA / "deepseek01b-scorecard.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    score_lines = [
        "# QUALITY.01B — Capability scorecard", "",
        "Các nhóm có thể trùng câu. RUNTIME_ERROR là lỗi provider, không chấm chất lượng nghiệp vụ.",
        "", "| Nhóm | Correct | Partial | Incorrect | Limitation | Runtime |",
        "| --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    for name, counts in groups.items():
        values = [counts.get(k, 0) for k in (
            "CORRECT", "PARTIAL", "INCORRECT", "JUSTIFIED_LIMITATION", "RUNTIME_ERROR")]
        score_lines.append(f"| {name} | " + " | ".join(map(str, values)) + " |")
    (DOCS / "quality01b_capability_scorecard.md").write_text(
        "\n".join(score_lines) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
