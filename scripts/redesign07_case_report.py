"""Render a non-sensitive summary of the local adjudication ledger."""

import json
from pathlib import Path

LABELS = {"CORRECT": "C", "PARTIAL": "P", "INCORRECT": "I",
          "UNNECESSARY_REFUSAL": "UR", "JUSTIFIED_LIMITATION": "JL",
          "RUNTIME_ERROR": "RE"}


def cell(row):
    label = LABELS[row["verdict"]]
    if label == "RE":
        return f"{label} · {', '.join(row['diagnostics'])}"
    counts = [str(c["exact_count"]) for c in (row.get("coverage") or [])
              if c.get("exact_count") is not None]
    facts = ", ".join(f"{k} {v}" for k, v in sorted(row["fact_kinds"].items()))
    pairs = row.get("pair_check")
    if pairs:
        facts += f"; cặp {pairs['matched']}/{pairs['expected']}"
    if counts:
        facts += "; đếm " + ", ".join(counts)
    return f"{label} · {facts.strip('; ') or 'không có dữ kiện'}"


def main():
    rows = [json.loads(line) for line in Path("data/redesign07-adjudicated.jsonl").read_text(
        encoding="utf-8").splitlines()]
    cases = {}
    for row in rows:
        cases.setdefault(row["case_id"], {})[row["arm"]] = row
    lines = ["# REDESIGN.07 — Kết quả từng câu", "",
             ("C = CORRECT, P = PARTIAL, I = INCORRECT, UR = UNNECESSARY_REFUSAL, "
              "JL = JUSTIFIED_LIMITATION, RE = lỗi nhà cung cấp. RE không tính vào chất lượng."), "",
             ("Các số là dữ kiện thực tế được công bố. Câu trả lời văn bản, tiêu chí, dữ kiện, "
             "trích dẫn và lý do chấm cho từng lượt nằm trong "
              "`data/redesign07-adjudicated.jsonl` (chỉ lưu cục bộ)."), "",
             "| Câu | A · initial | B · supplementary |", "| --- | --- | --- |"]
    for cid, pair in sorted(cases.items()):
        lines.append(f"| {cid} | {cell(pair['initial'])} | {cell(pair['supplementary'])} |")
    Path("docs/redesign07_case_results.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
