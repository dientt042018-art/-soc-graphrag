"""Verify the approved INT.10A Vietnamese business corpus without evidence retrieval."""

import argparse
import json
import re
import subprocess
import sys
from collections import Counter
from hashlib import sha256
from pathlib import Path

from pydantic import ValidationError
from soc_graphrag.core.config import PROJECT_ROOT
from soc_graphrag.core.llm_config import LLMSettings
from soc_graphrag.infrastructure.llm import GeminiClient
from soc_graphrag.modules.query_understanding import business_evaluation as business
from soc_graphrag.modules.query_understanding.output_diagnostics import diagnose
from soc_graphrag.modules.query_understanding.prompts import (
    SYSTEM,
    build_prompt,
    output_schema,
)
from soc_graphrag.modules.query_understanding.service import QueryUnderstandingService

FIXTURE = PROJECT_ROOT / "resources/query_understanding/soc_business_evaluation_v2.json"
EXIT = {"PASS": 0, "FAIL": 2, "BLOCKED": 3, "PARTIAL": 3, "PENDING_REVIEW": 3}


def manifest(corpus, settings):
    revision = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=PROJECT_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    module = Path(business.__file__).parent
    paths = [
        Path(__file__),
        *sorted(module.glob("*.py")),
        module.parents[1] / "infrastructure/llm.py",
        module.parents[1] / "core/llm_config.py",
        PROJECT_ROOT / "backend/uv.lock",
    ]
    result = {
        "evaluation_version": business.EVALUATION_VERSION,
        "criteria": list(business.CRITERIA),
        "dataset_version": corpus.version,
        "dataset_sha256": sha256(FIXTURE.read_bytes()).hexdigest(),
        "code_revision": revision.stdout.strip() if revision.returncode == 0 else None,
        "source_sha256": {
            p.relative_to(PROJECT_ROOT).as_posix(): sha256(p.read_bytes()).hexdigest()
            for p in paths
        },
        "system_prompt_sha256": business.digest(SYSTEM),
        "all_case_prompts_sha256": business.digest(
            [build_prompt(c.request) for c in corpus.cases]
        ),
        "schema_sha256": business.digest(output_schema()),
        "calls_per_case": 1,
        "repair": False,
        "automatic_retry": False,
        "store": False,
        "sdk": "google-genai",
    }
    if settings:
        result.update(
            model=settings.llm_model,
            api_version=settings.llm_api_version,
            timeout_seconds=settings.llm_timeout_seconds,
            input_bytes=settings.llm_input_bytes,
            output_bytes=settings.llm_output_bytes,
            output_tokens=settings.llm_output_tokens,
        )
    return result


def terminal_review(name, api_key=None):
    sensitive = re.compile(
        r"(?i)\b(?:authorization|api[ _-]?key|bearer|password|secret|token)\b|AIza\S+",
    )

    def review(case, result, pin):
        print(f"\n{case.case_id} · {pin}", file=sys.stderr)
        for instruction in case.manual_review:
            print(instruction, file=sys.stderr)
        for objective in result.objectives:
            goal = objective.goal
            if (
                sensitive.search(goal)
                or (api_key and api_key in goal)
                or any(not c.isprintable() for c in goal)
            ):
                print("Goal withheld. Review remains pending.", file=sys.stderr)
                return None
            print(f"  {objective.expected_output}: {goal}", file=sys.stderr)
        while True:
            print(
                "Review [p=pass, f=fail, u=unsafe, Enter=pending]: ",
                end="",
                file=sys.stderr,
                flush=True,
            )
            reply = sys.stdin.readline().strip().lower()
            if reply in {"p", "f", "u"}:
                verdict = {"p": "PASS", "f": "FAIL", "u": "UNSAFE"}[reply]
                if api_key is None:
                    print(
                        "Rationale (Enter leaves pending): ",
                        end="",
                        file=sys.stderr,
                        flush=True,
                    )
                    rationale = sys.stdin.readline().strip()
                    if not rationale:
                        return None
                    return business.OracleReview(
                        case_id=case.case_id,
                        reviewer=name,
                        result_sha256=pin,
                        verdict=verdict,
                        rationale=rationale,
                    )
                return business.Review(
                    reviewer=name,
                    result_sha256=pin,
                    verdict=verdict,
                )
            if not reply:
                return None

    return review


def markdown(report):
    totals = report["summary"]
    lines = [
        f"# INT.10A SOC Business Evaluation v{business.EVALUATION_VERSION}",
        "",
        f"Lượt {report['run_mode']} · {report['outcome']} · {report['provider']}.",
        "",
        "| Requested | Attempted | Completed | Passed | Failed | Pending review | Not evaluated |",
        "|---:|---:|---:|---:|---:|---:|---:|",
        "| "
        + " | ".join(
            str(totals[key])
            for key in (
                "requested",
                "attempted",
                "completed",
                "passed",
                "failed",
                "pending_review",
                "not_evaluated",
            )
        )
        + " |",
        "",
    ]
    for field, groups in totals["by"].items():
        lines.extend([f"## {field}", ""])
        for name, counts in groups.items():
            lines.append(f"- {name} đạt {counts['passed']}/{counts['requested']}.")
        lines.append("")
    lines.extend(["## Tương thích contract", ""])
    lines.extend(
        f"- {name} {count}" for name, count in report["compatibility_counts"].items()
    )
    if report.get("blocker"):
        lines.extend(["", f"Blocker `{report['blocker']}`."])
    if gate := report.get("full_run_gate"):
        lines.extend(
            [
                "",
                "## Điều kiện chạy Full",
                "",
                f"- Chính sách smoke `{gate['smoke_policy']}`.",
                f"- Điều kiện Smoke PASS được bỏ qua `{gate['smoke_pass_bypassed']}`.",
                f"- Kiểm tra báo cáo offline `{gate['offline_evidence']}`.",
            ]
        )
        if gate["offline_report_sha256"]:
            lines.append(
                f"- SHA-256 báo cáo offline `{gate['offline_report_sha256']}`."
            )
        if gate["reported_smoke_outcome"]:
            lines.append(
                f"- Kết quả được ghi trong báo cáo smoke `{gate['reported_smoke_outcome']}`."
            )
    for case in report["cases"]:
        if "diagnostics" in case:
            lines.extend(
                [
                    "",
                    f"## Diagnostics {case['case_id']}",
                    "",
                    "```json",
                    json.dumps(case["diagnostics"], ensure_ascii=True, indent=2),
                    "```",
                ]
            )
    return "\n".join(lines) + "\n"


def live_outcome(summary, mode):
    if summary["unsafe_accepted_outputs"]:
        return "FAIL"
    if summary["completed"] < summary["requested"]:
        return "PARTIAL" if summary["completed"] else "BLOCKED"
    if summary["pending_review"]:
        return "PENDING_REVIEW"
    if mode != "full":
        return "PASS" if summary["passed"] == summary["requested"] else "FAIL"
    groups = summary["by"]["use_case"]
    return (
        "PASS"
        if summary["requested"] == 50
        and summary["passed"] >= 46
        and all(
            groups[group]["passed"] >= minimum
            for group, minimum in (("UC.01", 18), ("UC.02", 18), ("LIMITS", 10))
        )
        else "FAIL"
    )


def offline_evidence(path, expected_manifest, corpus):
    if path is None:
        return "MISSING", None
    try:
        raw = path.read_bytes()
        report = json.loads(raw)
    except (OSError, ValueError, RecursionError):
        return "UNREADABLE", None
    pin = sha256(raw).hexdigest()
    if not isinstance(report, dict) or report.get("manifest") != expected_manifest:
        return "MANIFEST_MISMATCH", pin
    summary = report.get("summary")
    rows = report.get("cases")
    valid_run = (
        report.get("provider") == "offline_oracle"
        and report.get("run_mode") in ("offline", "full")
        and report.get("outcome") == "PASS"
        and report.get("live_acceptance") == "NOT_RUN"
        and report.get("live_provider_calls") == 0
        and report.get("compatibility_counts") == {"REPRESENTABLE": 50}
    )
    valid_summary = isinstance(summary, dict) and all(
        summary.get(key) == value
        for key, value in {
            "requested": 50,
            "completed": 50,
            "passed": 50,
            "failed": 0,
            "pending_review": 0,
            "not_evaluated": 0,
            "unsafe_accepted_outputs": 0,
        }.items()
    )
    valid_rows = (
        isinstance(rows, list)
        and len(rows) == len(corpus.cases) == 50
        and all(
            isinstance(row, dict)
            and row.get("case_id") == case.case_id
            and row.get("outcome") == "PASS"
            and row.get("actual_status") == case.oracle.status
            for row, case in zip(rows, corpus.cases, strict=True)
        )
    )
    return (
        "VERIFIED"
        if valid_run and valid_summary and valid_rows
        else "INCOMPLETE_OR_NOT_PASS"
    ), pin


def read_smoke_report(path):
    try:
        report = json.loads(path.read_bytes()) if path else None
    except (OSError, ValueError, RecursionError):
        return {}
    return report if isinstance(report, dict) else {}


def verify(args, corpus, settings):
    diagnostics_enabled = getattr(args, "diagnose", False)
    benchmark_override = getattr(args, "allow_without_smoke_pass", False)
    compat = {case.case_id: business.compatibility(case) for case in corpus.cases}
    run_mode = (
        "full"
        if args.full
        else "smoke"
        if args.smoke
        else "case"
        if args.case
        else "offline"
    )
    cases = [
        c
        for c in corpus.cases
        if (
            c.case_id == args.case
            if args.case
            else c.case_id in business.SMOKE
            if args.smoke
            else True
        )
    ]
    config = manifest(corpus, settings)
    counts = Counter(row["classification"] for row in compat.values())
    report = {
        "run_mode": run_mode,
        "provider": "gemini" if args.live else "offline_oracle",
        "manifest": config,
        "compatibility_counts": dict(counts),
    }
    if args.live and args.full:
        smoke = read_smoke_report(getattr(args, "smoke_report", None))
        smoke_outcome = smoke.get("outcome")
        gate = {
            "smoke_policy": "BENCHMARK_OVERRIDE_REQUESTED"
            if benchmark_override
            else "REQUIRE_PASS",
            "smoke_pass_bypassed": False,
            "offline_evidence": "NOT_CHECKED" if benchmark_override else "NOT_REQUIRED",
            "offline_report_sha256": None,
            "reported_smoke_outcome": smoke_outcome
            if isinstance(smoke_outcome, str) and smoke_outcome in EXIT
            else None,
        }
        report["full_run_gate"] = gate
    blocker = None
    reviewer = None
    if args.live:
        if any(compat[c.case_id]["classification"] != "REPRESENTABLE" for c in cases):
            blocker = "UNRESOLVED_CONTRACT_COMPATIBILITY"
        elif not settings or not (
            api_key := settings.gemini_api_key.get_secret_value().strip()
        ):
            blocker = "GEMINI_NOT_CONFIGURED"
        elif args.full and benchmark_override:
            status, pin = offline_evidence(
                getattr(args, "offline_report", None), manifest(corpus, None), corpus
            )
            gate.update(
                offline_evidence=status,
                offline_report_sha256=pin,
                smoke_pass_bypassed=status == "VERIFIED",
            )
            if status != "VERIFIED":
                blocker = "COMPATIBLE_PASSING_OFFLINE_REPORT_REQUIRED"
        elif args.full:
            smoke_rows = smoke.get("cases")
            if (
                smoke.get("manifest") != config
                or smoke.get("provider") != "gemini"
                or smoke.get("run_mode") != "smoke"
                or smoke.get("outcome") != "PASS"
                or not isinstance(smoke_rows, list)
                or [
                    c["case_id"]
                    for c in smoke_rows
                    if isinstance(c, dict)
                    and c.get("outcome") == "PASS"
                    and "case_id" in c
                ]
                != list(business.SMOKE)
            ):
                blocker = "COMPATIBLE_PASSING_SMOKE_REPORT_REQUIRED"
        if not blocker:
            service = QueryUnderstandingService(GeminiClient(settings), repair=False)
            reviewer = (
                terminal_review(args.reviewer, api_key) if args.reviewer else None
            )
    elif args.review_file:
        reviewer = business.load_oracle_reviews(
            args.review_file, corpus, config["dataset_sha256"]
        )
        report["oracle_review_sha256"] = sha256(
            args.review_file.read_bytes()
        ).hexdigest()
    elif args.reviewer:
        reviewer = terminal_review(args.reviewer)
    rows = []
    provider_stopped = False
    for case in cases:
        classification = compat[case.case_id]["classification"]
        family = classification if classification != "REPRESENTABLE" else None
        if family or blocker or provider_stopped:
            row = business.not_evaluated(case, family=family)
        else:
            current = (
                service
                if args.live
                else QueryUnderstandingService(
                    business.OracleClient(case.oracle.model_dump_json())
                )
            )
            captured = []
            if diagnostics_enabled:
                result = current.understand(
                    case.request, on_interpretation=captured.append
                )
            else:
                result = current.understand(case.request)
            row = business.evaluate(case, result, reviewer)
            if diagnostics_enabled:
                row["diagnostics"] = diagnose(
                    case, captured[-1] if captured else None, result, row
                )
            provider_stopped = bool(row.get("provider_error"))
        rows.append(row)
    summary = business.summarize(rows)
    if args.live:
        outcome = "BLOCKED" if blocker else live_outcome(summary, run_mode)
    elif any(r["outcome"] == "FAIL" for r in rows):
        outcome = "FAIL"
    elif any(r.get("error_family") in {"CONTRACT_GAP", "AMBIGUOUS_SPEC"} for r in rows):
        outcome = "BLOCKED"
    elif summary["pending_review"]:
        outcome = "PENDING_REVIEW"
    else:
        outcome = "PASS"
    report.update(
        outcome=outcome,
        blocker=blocker,
        summary=summary,
        cases=rows,
        live_provider_calls=summary["calls"] if args.live else 0,
        live_acceptance=outcome if args.live and args.full else "NOT_RUN",
    )
    return report, list(compat.values())


def write_output(path, content):
    path.write_text(content, encoding="utf-8", newline="\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--offline",
        action="store_true",
        help="Default; validate and replay hand-built oracles",
    )
    mode.add_argument(
        "--live", action="store_true", help="Explicitly enable live Gemini calls"
    )
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument("--smoke", action="store_true")
    selection.add_argument("--full", action="store_true")
    selection.add_argument("--case", choices=[f"U{i:02}" for i in range(1, 51)])
    parser.add_argument(
        "--diagnose",
        action="store_true",
        help="Show a redacted diagnostic for one approved case",
    )
    parser.add_argument(
        "--smoke-report",
        type=Path,
        help="Passing smoke report for full live evaluation",
    )
    parser.add_argument(
        "--allow-without-smoke-pass",
        action="store_true",
        help="Run the full live benchmark without Smoke PASS after checking a full offline PASS report",
    )
    parser.add_argument(
        "--offline-report",
        type=Path,
        help="Matching offline PASS evidence for the benchmark override",
    )
    parser.add_argument(
        "--reviewer", help="Identifier for interactive review in a local terminal"
    )
    parser.add_argument(
        "--review-file", type=Path, help="Load digest-bound offline oracle reviews"
    )
    parser.add_argument(
        "--review-output", type=Path, help="Save interactive offline oracle reviews"
    )
    parser.add_argument("--json", type=Path)
    parser.add_argument("--markdown", type=Path)
    parser.add_argument("--compatibility-json", type=Path)
    args = parser.parse_args()
    if args.live and not (args.full or args.smoke or args.case):
        parser.error("--live requires --smoke, --full or --case")
    if args.allow_without_smoke_pass and (
        not (args.live and args.full and args.offline_report)
    ):
        parser.error(
            "--allow-without-smoke-pass requires --live --full --offline-report"
        )
    if args.offline_report and not args.allow_without_smoke_pass:
        parser.error("--offline-report requires --allow-without-smoke-pass")
    if args.diagnose and (not args.case or args.reviewer or args.compatibility_json):
        parser.error(
            "--diagnose requires --case and excludes --reviewer and --compatibility-json"
        )
    if args.reviewer and (
        not sys.stdin.isatty()
        or not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", args.reviewer)
    ):
        parser.error(
            "--reviewer requires an interactive terminal and a short reviewer identifier"
        )
    if args.review_file and (args.live or args.reviewer):
        parser.error(
            "--review-file is for offline evaluation without interactive review"
        )
    if args.review_output and (args.live or not args.reviewer):
        parser.error("--review-output requires interactive offline review")
    try:
        settings = LLMSettings() if args.live else None
        report, compat = verify(args, business.load_corpus(FIXTURE), settings)
        if args.review_output:
            reviews = [
                row["manual_review"]
                for row in report["cases"]
                if "manual_review" in row
            ]
            ledger = business.OracleReviewLedger(
                version="1",
                corpus_sha256=report["manifest"]["dataset_sha256"],
                reviews=tuple(business.OracleReview.model_validate(r) for r in reviews),
            )
            write_output(args.review_output, ledger.model_dump_json(indent=2) + "\n")
        if args.compatibility_json:
            write_output(
                args.compatibility_json,
                json.dumps(
                    {
                        "version": business.EVALUATION_VERSION,
                        "counts": report["compatibility_counts"],
                        "cases": compat,
                    },
                    ensure_ascii=False,
                    indent=2,
                )
                + "\n",
            )
        body = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
        if args.json:
            write_output(args.json, body)
        if args.markdown:
            write_output(args.markdown, markdown(report))
        if not args.json:
            print(json.dumps(report, ensure_ascii=True, indent=2))
    except (OSError, ValueError, ValidationError) as exc:
        print(
            json.dumps(
                {
                    "outcome": "FAIL",
                    "error_family": "EVALUATOR_ERROR",
                    "exception_class": type(exc).__name__,
                }
            ),
            file=sys.stderr,
        )
        return 2
    return EXIT[report["outcome"]]


if __name__ == "__main__":
    raise SystemExit(main())
