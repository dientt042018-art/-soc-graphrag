"""Compare saved panel outputs with the registered oracle; no provider calls."""
import argparse
import json
import statistics
from collections import Counter
from pathlib import Path


DATA = Path("data")


def compare(attempt, expected):
    doc = attempt["result"]
    experiment = doc.get("experiment") or {}
    sections = experiment.get("sections", [])
    ops = experiment.get("operations", [])
    outputs = [o for section in sections for o in section["outputs"]]

    def ids(key, operation=None):
        return {row[key] for o in outputs if operation is None or o.get("operation") == operation
                for row in o.get("rows", []) if key in row}

    case = attempt["case_id"]
    oracle = next(iter(expected.values()))["rows"]
    checks = {}
    if case in ("U26", "H01"):
        pairs = {(m["seed_id"], m["match_id"]) for o in outputs for m in o.get("matches", [])
                 if m.get("rule") == "EC.03-O"}
        checks["canonical_pairs"] = pairs == {(r["seed"], r["match"]) for r in oracle}
        if case == "U26" and attempt["arm"] == "candidate":
            expected_account = expected["pairs"]["params"]["account"]
            checks["observed_account_search"] = any(
                op.get("operation") == "search" and op.get("event") == "ssh_login_accepted"
                and op.get("account") == expected_account and section["status"] == "COMPLETE"
                and {row["record_id"] for out in section["outputs"] for row in out.get("rows", [])
                     if "record_id" in row} == {r["seed"] for r in oracle}
                for op, section in zip(ops, sections))
        if case == "H01":
            checks["inspect_audit_endpoints"] = ids("record_id", "Inspect") == {r["match"] for r in oracle}
            checks["exact_pair_count"] = any(o.get("distinct") == "pair" and o.get("exact")
                                             and o.get("count") == len(oracle) for o in outputs)
    elif case == "U28":
        checks["scoped_identities"] = ids("entity_id", "EntitySearch") == {r["id"] for r in oracle}
    elif case == "U02":
        checks["event_ids"] = ids("record_id") == {r["id"] for r in oracle}
    elif case == "U15":
        expected_ids = {r["event"] for r in oracle if r["subtype"] in ("alert", "http_request")}
        expanded = ids("record_id", "Traverse")
        physical = {r["event_id"] for o in outputs if o.get("operation") == "Traverse"
                    for r in o.get("rows", []) if r.get("role") == "SOURCE_IP"}
        checks["expected_event_ids"] = expected_ids <= ids("record_id") | physical
        checks["typed_evidence"] = expected_ids <= expanded | physical
    elif case == "H02":
        paths = [row for o in outputs for row in o.get("rows", []) if row.get("role") == "SOURCE_IP"]
        checks["alert_paths"] = {r["edge_id"] for r in paths if r["event_id"] in {e["alert"] for e in oracle}} == {
            e["alert_edge"] for e in oracle}
        checks["scoped_identities"] = {r["entity_id"] for r in paths if r["event_id"] in {e["alert"] for e in oracle}} == {
            e["entity"] for e in oracle}
        flow_ids = {e["flow"] for e in oracle}
        physical_flows = {r["event_id"] for r in paths if r["event_id"] in flow_ids}
        typed_expansions = {
            row["record_id"] for op, section in zip(ops, sections)
            if op.get("operation") == "traverse" and op.get("role") == "source_ip"
            and op.get("event") in ("flow", "network")
            for o in section["outputs"] for row in o.get("rows", [])
            if row.get("source_event_type") == "flow"
        }
        checks["flow_path_evidence"] = physical_flows | typed_expansions == flow_ids
        checks["exact_distinct_count"] = any(o.get("distinct") == "entity" and o.get("exact")
                                             and o.get("count") == len({e["entity"] for e in oracle})
                                             for o in outputs)
    return {"case_id": case, "arm": attempt["arm"], "checks": checks, "status": doc.get("status"),
            "sections": [s["status"] for s in sections], "operations": ops,
            "dependency_diagnostics": [{"ordinal": i, "status": s["status"], "reason": s.get("reason")}
                                       for i, s in enumerate(sections)
                                       if s["status"] not in ("COMPLETE", "EMPTY")],
            "reader_calls": attempt["reader_calls"], "calls": attempt["calls"],
            "elapsed_ms": attempt["elapsed_ms"],
            "output_summary": [{"type": o.get("operation"), "status": o["status"],
                                "rows": len(o.get("rows", [])), "pairs": len(o.get("matches", [])),
                                "count": o.get("count"),
                                "subtypes": dict(Counter(r.get("source_event_type") for r in o.get("rows", [])
                                                         if "source_event_type" in r))}
                               for o in outputs]}


def main(targeted=False):
    registered = json.loads((DATA / "quality02d-preregistered.json").read_text(encoding="utf-8"))
    trace_name = "quality02d-targeted-attempts.jsonl" if targeted else "quality02d-panel-attempts.jsonl"
    trace = [json.loads(line) for line in (DATA / trace_name).read_text(
        encoding="utf-8").splitlines()]
    attempts = [compare(row, registered["oracle"][row["case_id"]]) for row in trace if "case_id" in row]
    arms = {}
    for arm in (("candidate",) if targeted else ("P0", "P1")):
        group = [row for row in attempts if row["arm"] == arm]
        calls = [call for row in group for call in row["calls"]]
        arms[arm] = {
            "attempts": len(group),
            "errors": dict(Counter(call["error"] for call in calls if call.get("error"))),
            "usage": {key: sum((call.get("usage") or {}).get(key) or 0 for call in calls)
                      for key in ("input_tokens", "cached_input_tokens", "output_tokens", "reasoning_tokens")},
            "reader_calls": sum(row["reader_calls"] for row in group),
            "median_request_ms": statistics.median(row["elapsed_ms"] for row in group) if group else None,
            "cost": {key: sum((call.get("published_price_estimate") or {}).get(key) or 0 for call in calls)
                     for key in ("usd_off_peak_lower", "usd_peak_upper")},
        }
    output = "quality02d-targeted-comparison.json" if targeted else "quality02d-oracle-comparison.json"
    (DATA / output).write_text(json.dumps({
        "snapshot_unchanged": trace[-1].get("snapshot_after") == registered["snapshot"],
        "arms": arms, "attempts": attempts,
    }, indent=2, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--targeted", action="store_true")
    main(parser.parse_args().targeted)
