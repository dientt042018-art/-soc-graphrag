"""Verify approved INT.10A oracles against the INT.10B planner without executing tools."""

import argparse
import json
from collections import Counter
from hashlib import sha256
from pathlib import Path

from soc_graphrag.core.config import PROJECT_ROOT
from soc_graphrag.modules.query_understanding.business_evaluation import (
    OracleClient,
    evaluate,
    load_corpus,
    load_oracle_reviews,
)
from soc_graphrag.modules.query_understanding.service import QueryUnderstandingService
from soc_graphrag.modules.retrieval_planning import (
    PlanStatus,
    RetrievalPlan,
    RetrievalPlanner,
)

FIXTURE = PROJECT_ROOT / "resources/query_understanding/soc_business_evaluation_v2.json"
REVIEWS = PROJECT_ROOT / "docs/int10a_fix02_oracle_reviews.json"
# Business coverage assessment, never an input to the planner or the oracle.
BUSINESS_LIMITS = {"U36": "AUDIT_TARGET_SUBTYPE_IS_NOT_A_TYPED_CORRELATION_CONSTRAINT"}


def verify() -> dict:
    corpus = load_corpus(FIXTURE)
    pin = sha256(FIXTURE.read_bytes()).hexdigest()
    reviewer = load_oracle_reviews(REVIEWS, corpus, pin)
    planner = RetrievalPlanner()
    rows = []
    for case in corpus.cases:
        query = QueryUnderstandingService(
            OracleClient(case.oracle.model_dump_json())
        ).understand(case.request)
        evaluation = evaluate(case, query, reviewer)
        result = planner.plan(query)
        expected_ready = case.oracle.status == "READY"
        ready = result.status is PlanStatus.READY
        plan = None
        round_trip = None
        if ready:
            plan = result.plan.model_dump(mode="json")
            restored = RetrievalPlan.model_validate_json(result.plan.model_dump_json())
            round_trip = planner.verify_plan(restored, query).status is PlanStatus.READY
        matched = (
            (ready and round_trip)
            if expected_ready
            else (
                result.status is PlanStatus.BLOCKED
                and result.reason == case.oracle.reason
            )
        )
        gap = BUSINESS_LIMITS.get(case.case_id)
        rows.append(
            {
                "case_id": case.case_id,
                "objective_oracle": evaluation["outcome"],
                "query_status": query.status,
                "plan_status": result.status,
                "reason": result.reason,
                "contract_check_passed": matched,
                "business_coverage": "BLOCKED"
                if gap
                else "READY"
                if ready
                else result.status,
                "business_gap": gap,
                "round_trip": round_trip,
                "plan": plan,
            }
        )
    passed = all(
        row["contract_check_passed"] and row["objective_oracle"] == "PASS"
        for row in rows
    )
    return {
        "outcome": "PASS" if passed else "FAIL",
        "fixture_sha256": pin,
        "oracle_review_sha256": sha256(REVIEWS.read_bytes()).hexdigest(),
        "planner_statuses": dict(Counter(row["plan_status"] for row in rows)),
        "business_coverage": dict(Counter(row["business_coverage"] for row in rows)),
        "oracle_passed": sum(row["objective_oracle"] == "PASS" for row in rows),
        "runtime_execution": "NOT_RUN",
        "llm_calls": 0,
        "cases": rows,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--json",
        type=Path,
        help="Write the report to a chosen file, rather than stdout",
    )
    args = parser.parse_args()
    report = verify()
    text = json.dumps(report, indent=2) + "\n"
    if args.json:
        args.json.write_text(text, encoding="utf-8", newline="\n")
    else:
        print(text, end="")
    return 0 if report["outcome"] == "PASS" else 2


if __name__ == "__main__":
    raise SystemExit(main())
