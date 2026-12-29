"""Summarize matched attempts while retaining provider failures in scheduled denominators."""
import json
from collections import Counter
from math import ceil
from pathlib import Path

root = Path("data")
live = [json.loads(line) for line in (root / "redesign03c-live.jsonl").read_text(encoding="utf-8").splitlines()]
semantic = json.loads((root / "redesign03c-semantic-audit.json").read_text(encoding="utf-8"))
evidence = json.loads((root / "redesign03c-evidence-audit.json").read_text(encoding="utf-8"))


def key(row):
    return row["group"], row["case"], row["arm"]


by_semantic = {key(row): row for row in semantic}
by_evidence = {key(row): row["checks"] for row in evidence}


def summarize(rows):
    s = [by_semantic[key(row)] for row in rows]
    e = [by_evidence[key(row)] for row in rows]
    elapsed = sorted(row["seconds"] for row in rows)
    return {
        "attempts": len(rows),
        "semantic": sum(row["pass"] for row in s),
        "evidence": sum(bool(checks) and all(checks.values()) for checks in e),
        "operation_selection": sum(row["operation_selection"] for row in s),
        "filter_fields": [sum(row["explicit_filter_fields"] is True for row in s),
                          sum(row["explicit_filter_fields"] is not None for row in s)],
        "invalid": sum(row["reason"] == "INVALID_MODEL_OUTPUT" for row in s),
        "contamination": sum(bool(row["extra_fields"]) for row in s),
        "missing_required": sum(bool(row["missing_fields"]) for row in s),
        "refusal": sum(row.get("unnecessary_refusal", False) for row in s),
        "dependency": [sum(row["dependencies"] is True for row in s),
                       sum(row["dependencies"] is not None for row in s)],
        "provider": dict(Counter(row["provider_error"] for row in rows if row.get("provider_error"))),
        "runtime_errors": sum(any(item["status"] == "ERROR" for branch in row.get("results", [])
                                  for item in branch["results"]) for row in rows),
        "input_tokens": sum((row.get("usage", {}).get("input_tokens") or 0) for row in rows),
        "output_tokens": sum((row.get("usage", {}).get("output_tokens") or 0) for row in rows),
        "token_records": sum(row.get("usage", {}).get("total_tokens") is not None for row in rows),
        "p50_seconds": elapsed[ceil(len(elapsed) * .50) - 1] if elapsed else None,
        "p95_seconds": elapsed[ceil(len(elapsed) * .95) - 1] if elapsed else None,
    }


report = {}
for group in dict.fromkeys(row["group"] for row in live):
    report[group] = {arm: summarize([row for row in live if row["group"] == group and row["arm"] == arm])
                     for arm in ("A", "B")}
main = [row for row in live if row["group"] == "main"]
provider_ok = Counter(row["case"] for row in main if not row.get("provider_error"))
report["main_provider_paired"] = {
    arm: summarize([row for row in main if row["arm"] == arm and provider_ok[row["case"]] == 2])
    for arm in ("A", "B")
}
(root / "redesign03c-summary.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
