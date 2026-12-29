"""Summarize the recorded run locally without invoking a provider."""

import json
import math
import statistics
from collections import Counter
from pathlib import Path


def read_rows(path):
    return [json.loads(line) for line in Path(path).read_text(encoding="utf-8").splitlines()]


def quantile(values, q):
    values = sorted(values)
    return values[max(0, math.ceil(len(values) * q) - 1)] if values else None


def main():
    raw = read_rows("data/redesign07-ab.jsonl")
    judgments = read_rows("data/redesign07-adjudicated.jsonl")
    requests = {r["case_id"]: r["workspace_request"] for r in json.loads(
        Path("data/simp01b/adjudication.json").read_text(encoding="utf-8-sig"))}
    attempts = [r for r in raw if "case_id" in r]
    report = {"snapshot": raw[-1], "arms": {}, "scope_checks": [],
              "follow_up": {"extra_operations": 0, "follow_up_errors": 0},
              "paired_scored": []}
    for arm in ("initial", "supplementary"):
        rows = [r for r in attempts if r["arm"] == arm]
        scores = [r for r in judgments if r["arm"] == arm]
        metrics = [r.get("result", {}).get("metrics", {}) for r in rows]
        elapsed = [r["elapsed_ms"] for r in rows]
        scored = [r for r in scores if r["quality_scored"]]
        report["arms"][arm] = {
            "scheduled": len(rows), "provider_attempts": sum(r["provider_attempts"] for r in rows),
            "verdicts": dict(Counter(r["verdict"] for r in scores)),
            "provider_errors": dict(Counter("|".join(r["diagnostics"]) for r in scores
                                            if not r["quality_scored"])),
            "quality_scored": len(scored),
            "elapsed_ms": {"sum": sum(elapsed), "median": statistics.median(elapsed),
                           "p95": quantile(elapsed, .95)},
            "reported_usage": {k: sum(m.get(k) or 0 for m in metrics)
                               for k in ("input_tokens", "output_tokens", "total_tokens",
                                         "neo4j_reads", "sqlite_ack_reads")},
        }
        for row in rows:
            result = row.get("result", {})
            experiment = result.get("experiment") or {}
            if arm == "supplementary":
                report["follow_up"]["extra_operations"] += max(
                    0, len(experiment.get("operations", [])) - experiment.get("initial_operations", 0))
                report["follow_up"]["follow_up_errors"] += bool(experiment.get("follow_up_error"))
            request = requests[row["case_id"]]
            for event in result.get("graph", {}).get("events", []):
                props = event.get("props", {})
                issues = []
                if str(props.get("environment_id")) != str(request.get("environment_id")):
                    issues.append("environment")
                if request.get("source_ids") and props.get("source_id") not in request["source_ids"]:
                    issues.append("source")
                scope = request.get("scope")
                if scope and scope not in [props.get(k) for k in
                                            ("sensor_scope", "host_scope", "account_observation_scope")]:
                    issues.append("scope")
                window = request.get("time") or {}
                stamp = props.get("record_time_ms")
                if stamp is not None and ((window.get("start_ms") is not None and stamp < window["start_ms"])
                    or (window.get("end_ms") is not None and stamp > window["end_ms"])):
                    issues.append("time")
                if issues:
                    report["scope_checks"].append({"case_id": row["case_id"], "arm": arm,
                                                   "issues": issues})
    by_id = {}
    for row in judgments:
        by_id.setdefault(row["case_id"], {})[row["arm"]] = row
    for cid, pair in sorted(by_id.items()):
        if len(pair) == 2 and all(row["quality_scored"] for row in pair.values()):
            report["paired_scored"].append({"case_id": cid, **{
                arm: row["verdict"] for arm, row in pair.items()}})
    Path("data/redesign07-summary.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps({k: v for k, v in report.items() if k not in ("scope_checks", "paired_scored")},
                     indent=2))
    print(f"Scope flags {len(report['scope_checks'])}; paired scored {len(report['paired_scored'])}")


if __name__ == "__main__":
    main()
