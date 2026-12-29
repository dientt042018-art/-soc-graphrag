"""Build local-only REDESIGN.07 review sheets from recorded Workspace responses."""

import argparse
import json
from collections import Counter
from pathlib import Path


def load_rows(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def review_row(row, case):
    result = row.get("result", {})
    response = result.get("response", {})
    objectives = response.get("objective_results", [])
    facts = [fact for objective in objectives for fact in objective.get("facts", [])]
    pairs = sorted((f.get("seed_id"), f.get("match_id")) for f in facts
                   if f.get("kind") == "correlations" and f.get("seed_id") and f.get("match_id"))
    expected = case.get("canonical_check") or {}
    gold_pairs = sorted((p[0], p[1]) for p in expected.get("pairs", []))
    return {
        "case_id": row["case_id"], "arm": row["arm"],
        "question": case["workspace_request"]["question"],
        "expected_semantics": case["expected_semantics"],
        "expected_candidate_counts": case.get("expected_candidate_counts"),
        "expected_canonical": expected,
        "status": result.get("status"), "diagnostics": result.get("diagnostics"),
        "answer": response.get("answer"),
        "limitations": response.get("limitations"),
        "coverage": response.get("coverage"),
        "objectives": objectives,
        "fact_kinds": dict(Counter(f.get("kind") for f in facts)),
        "event_types": dict(Counter(f.get("source_event_type") for f in facts
                                     if f.get("kind") == "events")),
        "pair_check": {"expected": len(gold_pairs), "returned": len(pairs),
                       "matched": len(set(pairs) & set(gold_pairs)),
                       "extra": len(set(pairs) - set(gold_pairs))} if gold_pairs else None,
        "metrics": result.get("metrics"), "elapsed_ms": row.get("elapsed_ms"),
        "provider_attempts": row.get("provider_attempts"),
        "follow_up_error": (result.get("experiment") or {}).get("follow_up_error"),
        "operations": (result.get("experiment") or {}).get("operations"),
        "http_status": row.get("http_status"), "error": row.get("error"),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, default=Path("data/redesign07-ab.jsonl"))
    parser.add_argument("--output", type=Path, default=Path("data/redesign07-review.jsonl"))
    args = parser.parse_args()
    cases = {c["case_id"]: c for c in json.loads(
        Path("data/simp01b/adjudication.json").read_text(encoding="utf-8-sig"))}
    rows = load_rows(args.input)
    with args.output.open("w", encoding="utf-8") as out:
        for row in rows:
            if "case_id" in row:
                print(json.dumps(review_row(row, cases[row["case_id"]]), ensure_ascii=False), file=out)
    print(f"Wrote local review sheet {args.output}")


if __name__ == "__main__":
    main()
