"""Summarize the recorded panel attempts without contacting the provider."""
import json
import math
import statistics
from collections import Counter
from pathlib import Path

REVIEWS = {
    "U02": ("+++++", "+++++", "Correct scoped alert query and three events."),
    "U04": ("+++++", "+++++", "Exact HTTP count of 72."),
    "U10": ("+++++", "+++++", "All three expected groups, total 37."),
    "U15": ("xxx~~", "xxx~~", "D/E retrieve alert and HTTP observations without the requested typed relationship path."),
    "U19": ("+++++", "+++++", "DNS seeds and 12 EC.02 candidate pairs. Analysis remains a response task."),
    "U26": ("-----", "-----", "Scoped EntitySearch is empty. No EC.03-O evidence despite three oracle pairs."),
    "U28": ("+x~+~", "+x~+~", "A/D reach host witnesses. C/E return account scopes but fail the device dependency."),
    "U32": ("+++++", "+++++", "Three SSH seeds and three EC.03-O pairs. A common session remains unproven."),
    "U37": ("xxx~~", "xxx~~", "D/E choose identities but broaden SSH to Authentication and get no identity seeds."),
    "U40": ("+++++", "+++++", "Two separate account identities with three SSH events each."),
    "U41": ("+++++", "nnnnn", "Correct relative-time clarification, no retrieval requested."),
    "U49": ("+++++", "nnnnn", "Correct unsupported external CTI, no retrieval requested."),
}
LABELS = {"+": "CORRECT", "~": "PARTIAL", "-": "INCORRECT", "x": "PROVIDER_ERROR", "n": "N/A"}

def assess(row):
    result = row.get("result") or {}
    exp = result.get("experiment") or {}
    response = result.get("response") or {}
    ops = exp.get("operations") or []
    facts = [f for o in response.get("objective_results", []) for f in o.get("facts", [])]
    case = row["case_id"]
    if not row["calls"] or any(c.get("error") for c in row["calls"]):
        return "UNSCORED", "UNSCORED"

    def has(kind, **params):
        return any(o.get("operation") == kind and all(o.get(k) == v for k, v in params.items())
                   for o in ops)

    def count(kind):
        return sum(f.get("kind") == kind for f in facts)

    if case == "U02":
        return has("search", event="alert", ip="172.19.131.174"), count("events") == 3
    if case == "U04":
        return has("aggregate", event="http_request", ip="172.19.131.174"), any(f.get("count") == 72 for f in facts)
    if case == "U10":
        groups = {g["value"]: g["count"] for f in facts for g in f.get("groups", [])}
        return has("aggregate", group="source_event_type"), groups == {"alert": 6, "dns": 5, "flow": 26}
    if case in ("U19", "U26", "U32"):
        rule = "dns_flow" if case == "U19" else "ssh_audit"
        event = "dns" if case == "U19" else "ssh_login_accepted"
        wanted = {"event": event, **({"account": "jhall"} if case == "U26" else {})}
        dependency = any(isinstance(o.get("seed"), int) and 0 <= o["seed"] < i
                         and ops[o["seed"]].get("operation") == "search"
                         and all(ops[o["seed"]].get(k) == v for k, v in wanted.items())
                         for i, o in enumerate(ops) if o.get("operation") == "correlate" and o.get("rule") == rule)
        return dependency, "REVIEW_PAIRS" if count("correlations") else False
    if case == "U15":
        typed = has("entities", entity="IPAddress", value="172.19.131.174")
        return typed and all(has("traverse", event=e) for e in ("alert", "http_request")), "REVIEW_PATHS"
    if case in ("U28", "U37", "U40"):
        entity = has("entities", entity="Account", value="jhall" if case == "U40" else "ait")
        return entity and (case == "U28" or has("traverse", role="observed_account")), "REVIEW_SCOPE"
    if case == "U41":
        return result.get("status") == "CLARIFICATION", "N/A"
    if case == "U49":
        return result.get("status") == "BLOCKED" and has("unsupported"), "N/A"
    raise ValueError(case)


def main():
    data = Path("data")
    rows = [json.loads(line) for line in (data / "quality01c-attempts.jsonl").read_text(
        encoding="utf-8").splitlines()]
    header = rows[0]
    attempts = [r for r in rows if "case_id" in r]
    assert len({(r["arm"], r["case_id"]) for r in attempts}) == len(attempts)
    summary = {}
    for arm in header["arms"]:
        group = [r for r in attempts if r["arm"] == arm]
        calls = [c for r in group for c in r["calls"]]
        usage = [c["usage"] for c in calls if (c.get("usage") or {}).get("input_tokens") is not None]
        latencies = sorted(r["elapsed_ms"] for r in group)
        summary[arm] = {
            "attempts": len(group),
            "provider_success": sum(c.get("response_status") == "completed" and not c.get("error") for c in calls),
            "errors": dict(Counter(c["error"] for c in calls if c.get("error"))),
            "incomplete_reasons": dict(Counter(c.get("incomplete_reason") or "missing" for c in calls
                                               if c.get("error") == "INCOMPLETE")),
            "read_timeout": sorted({c["http_timeouts"]["read"] for c in calls if c.get("http_timeouts")}),
            "usage_observed": len(usage),
            "reasoning_observed": sum(u.get("reasoning_tokens") is not None for u in usage),
            "reasoning_tokens": sum(u["reasoning_tokens"] for u in usage if u.get("reasoning_tokens") is not None),
            "non_reasoning_tokens": sum(u["output_tokens"] - u["reasoning_tokens"] for u in usage
                                        if u.get("reasoning_tokens") is not None and u.get("output_tokens") is not None),
            "median_ms": statistics.median(latencies) if latencies else None,
            "p95_ms": latencies[math.ceil(.95 * len(latencies)) - 1] if latencies else None,
            "cost_bounds_usd": [sum((c.get("published_price_estimate") or {}).get(key, 0) for c in calls)
                                for key in ("usd_off_peak_lower", "usd_peak_upper")],
        }
    (data / "quality01c-metrics.json").write_text(json.dumps({
        "snapshot_verified": rows[-1].get("snapshot_after") == header["snapshot_before"], "arms": summary,
    }, indent=2), encoding="utf-8")
    with (data / "quality01c-screening.jsonl").open("w", encoding="utf-8") as out:
        for r in attempts:
            intent, evidence = assess(r)
            print(json.dumps({"arm": r["arm"], "case_id": r["case_id"],
                              "operation_check": intent, "evidence_check": evidence}), file=out)
    with (data / "quality01c-adjudication.jsonl").open("w", encoding="utf-8") as out:
        for r in attempts:
            i = "ABCDE".index(r["arm"])
            semantic, retrieval, note = REVIEWS[r["case_id"]]
            errors = [c["error"] for c in r["calls"] if c.get("error")]
            assert bool(errors) == (semantic[i] == "x")
            print(json.dumps({"arm": r["arm"], "case_id": r["case_id"],
                              "semantic": LABELS[semantic[i]], "retrieval": LABELS[retrieval[i]],
                              "provider_errors": errors, "review": ", ".join(errors) if errors else note}), file=out)
    for r in sorted(attempts, key=lambda row: (row["case_id"], row["arm"])):
        result = r.get("result") or {}
        response = result.get("response") or {}
        ops = (result.get("experiment") or {}).get("operations")
        stages = [(o.get("objective_id"), len(o.get("facts", [])),
                   [f["count"] for f in o.get("facts", []) if "count" in f])
                  for o in response.get("objective_results", [])]
        print(r["case_id"], r["arm"], result.get("status"), ops, stages, result.get("diagnostics"),
              [c.get("error") for c in r["calls"] if c.get("error")])


if __name__ == "__main__":
    main()
