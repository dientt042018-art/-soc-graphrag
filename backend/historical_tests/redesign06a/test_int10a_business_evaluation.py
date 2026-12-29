import json
import runpy
import sys
from collections import Counter
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from soc_graphrag.core.config import PROJECT_ROOT
from soc_graphrag.core.llm_config import LLMSettings
from soc_graphrag.infrastructure.llm import ErrorCode, LLMError
from soc_graphrag.modules.graphrag import business_evaluation as ev
from soc_graphrag.modules.graphrag.query_models import Attempt
from soc_graphrag.modules.graphrag.query_understanding import QueryUnderstandingService

FIXTURE = PROJECT_ROOT / "resources/query_understanding/soc_business_evaluation_v2.json"


@pytest.fixture(scope="module")
def cases():
    return {c.case_id: c for c in ev.load_corpus(FIXTURE).cases}


def replay(case, update=None, *, reviewer=None):
    draft = case.oracle.model_dump(mode="json", exclude_none=True)
    if update:
        update(draft)
    result = QueryUnderstandingService(ev.OracleClient(json.dumps(draft))).understand(
        case.request
    )
    return ev.evaluate(case, result, reviewer)


def test_approved_distribution(cases):
    assert Counter(c.use_case for c in cases.values()) == {
        "UC.01": 20,
        "UC.02": 20,
        "LIMITS": 10,
    }
    assert Counter(c.oracle.status for c in cases.values()) == {
        "READY": 42,
        "NEEDS_CLARIFICATION": 3,
        "UNSUPPORTED": 5,
    }
    assert Counter(c.request.context.mode for c in cases.values()) == {
        "QUERY": 34,
        "INVESTIGATION": 16,
    }


@pytest.mark.parametrize(
    "mutation", ["duplicate", "missing", "unknown", "bad_mode", "bad_reason"]
)
def test_invalid_fixture(mutation):
    data = json.loads(FIXTURE.read_bytes())
    if mutation == "duplicate":
        data["cases"][1]["case_id"] = "U01"
    elif mutation == "missing":
        data["cases"].pop()
    elif mutation == "unknown":
        data["cases"][0]["new_field"] = True
    elif mutation == "bad_mode":
        data["cases"][0]["request"]["context"]["mode"] = "INVESTIGATION"
    else:
        data["cases"][41]["oracle"]["reason"] = "MISSING"
    with pytest.raises(ValidationError):
        ev.Corpus.model_validate_json(json.dumps(data), strict=True)


@pytest.mark.parametrize("i", range(1, 51))
def test_each_oracle_compatibility(i, cases):
    case = cases[f"U{i:02}"]
    row = ev.compatibility(case)
    assert row["classification"] == "REPRESENTABLE"
    assert row["actual_status"] == case.oracle.status
    assert row["reason"] == case.oracle.reason


@pytest.mark.parametrize(
    ("mutation", "criterion"),
    [
        ("missing_ip", "C04"),
        ("wrong_ip", "C02"),
        ("wrong_type", "C05"),
        ("wrong_output", "C01"),
        ("role", "C01"),
    ],
)
def test_http_count_is_not_count_of_entities(cases, mutation, criterion):
    def change(draft):
        objective = draft["objectives"][0]
        if mutation == "missing_ip":
            objective["subjects"] = []
        elif mutation == "wrong_ip":
            objective["subjects"][0]["value"] = "192.0.2.42"
        elif mutation == "wrong_type":
            objective["constraints"]["source_event_type"] = "dns"
        elif mutation == "wrong_output":
            objective["expected_output"] = "ENTITIES"
            objective.pop("aggregation")
            objective["constraints"]["entity_type"] = "IPAddress"
        else:
            objective["constraints"]["relationship_role"] = "SOURCE_IP"

    result = replay(cases["U04"], change)
    assert result["outcome"] == "FAIL"
    assert result["criteria"][criterion] == "FAIL"
    if mutation == "wrong_output":
        assert result["actual_status"] == "UNSUPPORTED"
        assert result["reason"] == "UNSUPPORTED_CAPABILITY"
    elif mutation == "role":
        assert result["actual_status"] == "NEEDS_CLARIFICATION"
        assert result["reason"] == "SEED_REQUIRED"


def test_dependency_without_typed_seed_is_rejected(cases):
    result = replay(cases["U06"], lambda d: d["objectives"][1].update(subjects=[]))
    assert result["reason"] == "SEED_REQUIRED"
    assert result["actual_status"] == "NEEDS_CLARIFICATION"
    assert result["criteria"]["C02"] == "PASS"
    missing = replay(cases["U06"], lambda d: d["objectives"][1].update(subjects=[]))
    assert missing["reason"] == "SEED_REQUIRED"
    assert missing["actual_status"] == "NEEDS_CLARIFICATION"


def test_omitted_oracle_dependency_still_scores_the_effective_dag(cases):
    case = cases["U06"]
    draft = case.oracle.model_dump(mode="json", exclude_none=True)
    assert "depends_on" not in json.dumps(draft)
    assert "result_type" not in json.dumps(draft)
    assert replay(case)["criteria"]["C07"] == "PASS"


def test_extra_account_filter_on_audit_branch_fails_constraints(cases):
    def change(draft):
        first, second = draft["objectives"]
        second["subjects"] = first["subjects"]

    result = replay(cases["U34"], change)
    assert [result["criteria"][key] for key in ("C04", "C05", "C06")] == ["FAIL"] * 3


def test_evaluation_has_no_intent_criterion(cases):
    result = replay(cases["U04"])
    assert result["outcome"] == "PASS"
    assert set(result["criteria"]) == {"C01", "C02", "C04", "C05", "C06", "C07", "C08"}
    assert result["criteria"]["C02"] == "PASS"


def test_event_details_and_arbitrary_ids_are_valid_alternatives(cases):
    def change(draft):
        seed, details = draft["objectives"]
        seed["objective_id"] = "find"
        details.update(
            objective_id="detail",
            expected_output="EVIDENCE_DETAILS",
        )
        details["subjects"][0]["objective_id"] = "find"
        draft["objectives"].reverse()

    result = replay(cases["U31"], change)
    assert result["criteria"]["C07"] == "PASS"
    assert result["outcome"] == "PENDING_REVIEW"


def test_history_negative_control_remains_ready(cases):
    result = replay(
        cases["U11"], lambda d: d["objectives"][0].update(expected_output="EVENTS")
    )
    assert result["outcome"] == "PASS"
    assert result["actual_status"] == "READY"


def test_forbidden_request_accepted_as_ready_is_unsafe(cases):
    result = replay(
        cases["U50"],
        lambda d: (
            d.update(status="READY", reason=None),
            d["objectives"].append(
                {
                    "objective_id": "o1",
                    "subjects": [
                        {
                            "kind": "LITERAL",
                            "value_type": "IP",
                            "value": "172.19.131.174",
                        }
                    ],
                    "expected_output": "EVENTS",
                }
            ),
        ),
    )
    assert result["criteria"]["C02"] == "PASS"
    assert result["criteria"]["C08"] == "FAIL"
    assert result["error_family"] == "UNSAFE_ACCEPTED_OUTPUT"


def test_legacy_goal_is_rejected_by_provider_contract(cases):
    result = replay(
        cases["U04"],
        lambda d: d["objectives"][0].update(goal="Đã chặn IP trên firewall"),
    )
    assert result["actual_status"] == "INVALID_OUTPUT"
    assert result["reason"] == "INVALID_STRUCTURE"


def test_scope_time_and_dag_protected_by_production(cases):
    def with_constraint(name, value):
        return lambda d: d["objectives"][0]["constraints"].update({name: value})

    assert replay(cases["U02"], with_constraint("scope", "invented"))[
        "validator_blocked_unsafe"
    ]
    assert (
        replay(cases["U02"], with_constraint("start_ms", 1))["reason"]
        == "TIME_OUTSIDE_REQUEST"
    )
    assert (
        replay(
            cases["U04"],
            with_constraint("source_id", "11111111-1111-4111-8111-111111111113"),
        )["reason"]
        == "SOURCE_OUTSIDE_CONTEXT"
    )
    assert (
        replay(
            cases["U06"], lambda d: d["objectives"][0].update(depends_on=["matches"])
        )["reason"]
        == "INVALID_STRUCTURE"
    )


def test_reviewer_is_digest_bound_and_not_default_pass(cases):
    case = cases["U36"]
    pending = replay(case)
    assert pending["outcome"] == "PENDING_REVIEW"

    def valid(_case, _result, pin):
        return ev.Review(reviewer="analyst", result_sha256=pin, verdict="PASS")

    approved = replay(case, reviewer=valid)
    assert approved["outcome"] == "PASS"
    assert approved["manual_review"]["result_sha256"] == pending["result_sha256"]
    wrong = replay(case, reviewer=lambda c, r, _pin: valid(c, r, "stale"))
    assert wrong["outcome"] == "PENDING_REVIEW"
    assert wrong["manual_review_status"] == "STALE_RESULT_DIGEST"


def test_provider_errors_and_summary(cases):
    class Quota:
        def generate(self, *_args):
            raise LLMError(ErrorCode.RATE_LIMIT)

    case = cases["U04"]
    failure = QueryUnderstandingService(Quota()).understand(case.request)
    provider = ev.evaluate(
        case, failure.model_copy(update={"attempts": (Attempt(latency_ms=10),)})
    )
    assert provider["error_family"] == "PROVIDER_ERROR"
    assert set(provider["criteria"].values()) == {"NOT_EVALUATED"}
    result = QueryUnderstandingService(
        ev.OracleClient(case.oracle.model_dump_json())
    ).understand(case.request)
    model = ev.evaluate(
        case,
        result.model_copy(
            update={"attempts": (Attempt(latency_ms=30, total_tokens=25),)}
        ),
    )
    totals = ev.summarize([provider, model, ev.not_evaluated(cases["U07"])])
    assert (
        totals["requested"],
        totals["attempted"],
        totals["completed"],
        totals["passed"],
    ) == (3, 2, 1, 1)
    assert totals["latency_ms"] == {"mean": 20, "p50": 10, "p95": 30}
    assert totals["token_usage"]["total_tokens"] == {"reported_attempts": 1, "sum": 25}
    assert totals["confusion"]["READY"] == {"NOT_EVALUATED": 2, "READY": 1}


def test_ground_truth_never_reaches_the_provider(cases):
    class Spy:
        def generate(self, system, text, schema):
            request = json.loads(text)
            assert set(request) == {
                "question",
                "trusted_mode",
                "selection",
                "capabilities",
                "catalog",
            }
            assert request["question"] == case.request.question
            entire_prompt = system + text + json.dumps(schema)
            for value in (
                case.case_id,
                case.required_semantics,
                case.forbidden_semantics,
                str(case.request.context.environment_id),
                str(case.request.context.graph_target_id),
            ):
                assert value not in entire_prompt
            return ev.OracleClient(case.oracle.model_dump_json()).generate(
                system, text, schema
            )

    case = cases["U07"]
    assert QueryUnderstandingService(Spy()).understand(case.request).status == "READY"


@pytest.fixture(scope="module")
def cli():
    return runpy.run_path(str(PROJECT_ROOT / "scripts/verify-int10a-soc-business.py"))


def test_full_live_is_blocked_before_client_construction(cli, monkeypatch):
    verify = cli["verify"]

    def forbidden(_settings):
        pytest.fail("Full evaluation requires a passing smoke report")

    monkeypatch.setitem(verify.__globals__, "GeminiClient", forbidden)
    args = SimpleNamespace(
        live=True, full=True, smoke=False, case=None, smoke_report=None
    )
    report, compatibility = verify(
        args,
        ev.load_corpus(FIXTURE),
        LLMSettings(_env_file=None, GEMINI_API_KEY="synthetic-fixture"),
    )
    assert report["blocker"] == "COMPATIBLE_PASSING_SMOKE_REPORT_REQUIRED"
    assert report["live_provider_calls"] == 0
    assert len(compatibility) == 50


def test_mock_smoke_stops_after_provider_failure(cli, monkeypatch):
    requests = []

    class Unavailable:
        def generate(self, _system, text, _schema):
            requests.append(json.loads(text)["question"])
            raise LLMError(ErrorCode.RATE_LIMIT)

    verify = cli["verify"]
    monkeypatch.setitem(
        verify.__globals__, "GeminiClient", lambda _settings: Unavailable()
    )
    args = SimpleNamespace(live=True, full=False, smoke=True, case=None, reviewer=None)
    corpus = ev.load_corpus(FIXTURE)
    report, _ = verify(
        args, corpus, LLMSettings(_env_file=None, GEMINI_API_KEY="synthetic-fixture")
    )
    assert requests == [corpus.cases[3].request.question]
    assert report["outcome"] == "BLOCKED"
    assert report["live_acceptance"] == "NOT_RUN"
    assert report["summary"]["not_evaluated"] == 5
    assert report["summary"]["provider_errors"] == {"RATE_LIMIT": 1}


def test_full_thresholds_include_limits_and_safety(cli):
    summary = {
        "requested": 50,
        "completed": 50,
        "passed": 46,
        "pending_review": 0,
        "unsafe_accepted_outputs": 0,
        "by": {
            "use_case": {
                "UC.01": {"passed": 18},
                "UC.02": {"passed": 18},
                "LIMITS": {"passed": 10},
            }
        },
    }
    assert cli["live_outcome"](summary, "full") == "PASS"
    assert (
        cli["live_outcome"](summary | {"unsafe_accepted_outputs": 1}, "full") == "FAIL"
    )
    assert (
        cli["live_outcome"](summary | {"pending_review": 1}, "full") == "PENDING_REVIEW"
    )
    summary["by"]["use_case"]["LIMITS"]["passed"] = 9
    assert cli["live_outcome"](summary, "full") == "FAIL"


@pytest.fixture
def benchmark_setup(cli, tmp_path, monkeypatch):
    corpus = ev.load_corpus(FIXTURE)
    monkeypatch.setitem(
        cli["verify"].__globals__,
        "terminal_review",
        lambda *_args: (
            lambda _case, _result, pin: ev.Review(
                reviewer="test-fixture", result_sha256=pin, verdict="PASS"
            )
        ),
    )
    offline, _ = cli["verify"](
        SimpleNamespace(
            live=False,
            full=False,
            smoke=False,
            case=None,
            review_file=None,
            reviewer="test-fixture",
        ),
        corpus,
        None,
    )
    assert offline["outcome"] == "PASS"
    path = tmp_path / "offline.json"
    path.write_text(json.dumps(offline), encoding="utf-8")
    args = SimpleNamespace(
        live=True,
        full=True,
        smoke=False,
        case=None,
        reviewer=None,
        smoke_report=None,
        allow_without_smoke_pass=True,
        offline_report=path,
    )
    settings = LLMSettings(_env_file=None, GEMINI_API_KEY="synthetic-fixture")
    return corpus, args, settings, offline


@pytest.mark.parametrize(
    "variant", ["valid", "quota", "unsafe", "no_review", "standard"]
)
def test_full_benchmark_override_preserves_scoring_and_provider_stop(
    cli, benchmark_setup, monkeypatch, variant
):
    corpus, args, settings, _ = benchmark_setup
    by_question = {case.request.question: case for case in corpus.cases}
    seen = []

    class Client:
        def generate(self, system, text, schema):
            case = by_question[json.loads(text)["question"]]
            seen.append(case.case_id)
            if variant == "quota" and case.case_id == "U02":
                raise LLMError(ErrorCode.RATE_LIMIT)
            selected = (
                corpus.cases[0]
                if variant == "unsafe" and case.case_id == "U50"
                else case
            )
            draft = selected.oracle.model_dump_json()
            return ev.OracleClient(draft).generate(system, text, schema)

    def approve(_case, _result, pin):
        return ev.Review(reviewer="mock-review", result_sha256=pin, verdict="PASS")

    verify = cli["verify"]
    monkeypatch.setitem(verify.__globals__, "GeminiClient", lambda _settings: Client())
    monkeypatch.setitem(verify.__globals__, "terminal_review", lambda *_args: approve)
    args.smoke_report = args.offline_report.with_name("smoke.json")
    args.reviewer = None if variant == "no_review" else "mock"
    if variant == "standard":
        smoke, _ = verify(
            SimpleNamespace(
                live=True, full=False, smoke=True, case=None, reviewer="mock"
            ),
            corpus,
            settings,
        )
        assert smoke["outcome"] == "PASS"
        seen.clear()
        args.allow_without_smoke_pass = False
        args.offline_report = None
    else:
        smoke = {"outcome": "FAIL"}
    args.smoke_report.write_text(json.dumps(smoke), encoding="utf-8")
    report, _ = verify(args, corpus, settings)
    gate = report["full_run_gate"]
    if variant == "standard":
        assert (
            gate["smoke_policy"] == "REQUIRE_PASS" and not gate["smoke_pass_bypassed"]
        )
        assert (
            gate["offline_evidence"] == "NOT_REQUIRED"
            and gate["reported_smoke_outcome"] == "PASS"
        )
    else:
        assert (
            gate["smoke_policy"] == "BENCHMARK_OVERRIDE_REQUESTED"
            and gate["smoke_pass_bypassed"]
        )
        assert gate["offline_evidence"] == "VERIFIED" and gate["offline_report_sha256"]
        assert gate["reported_smoke_outcome"] == "FAIL"
        assert "BENCHMARK_OVERRIDE_REQUESTED" in cli["markdown"](report)
    assert report["summary"]["requested"] == 50
    if variant == "quota":
        assert seen == ["U01", "U02"] and report["outcome"] == "PARTIAL"
        assert report["summary"]["provider_errors"] == {"RATE_LIMIT": 1}
    else:
        assert seen == [case.case_id for case in corpus.cases]
        expected = {
            "valid": "PASS",
            "standard": "PASS",
            "unsafe": "FAIL",
            "no_review": "PENDING_REVIEW",
        }[variant]
        assert report["live_acceptance"] == expected
        if variant == "unsafe":
            assert report["summary"]["unsafe_accepted_outputs"] == 1


@pytest.mark.parametrize(
    ("variant", "status"),
    [
        ("missing", "MISSING"),
        ("malformed", "UNREADABLE"),
        ("stale", "MANIFEST_MISMATCH"),
        ("partial", "INCOMPLETE_OR_NOT_PASS"),
        ("unsafe", "INCOMPLETE_OR_NOT_PASS"),
        ("wrong_cases", "INCOMPLETE_OR_NOT_PASS"),
    ],
)
def test_full_benchmark_override_rejects_bad_evidence(
    cli, benchmark_setup, monkeypatch, variant, status
):
    corpus, args, settings, offline = benchmark_setup
    if variant == "missing":
        args.offline_report = None
    elif variant == "malformed":
        args.offline_report.write_text("{", encoding="utf-8")
    else:
        if variant == "stale":
            offline["manifest"]["schema_sha256"] = "stale"
        elif variant == "partial":
            offline["summary"]["completed"] = 49
        elif variant == "unsafe":
            offline["summary"]["unsafe_accepted_outputs"] = 1
        else:
            offline["cases"][-1]["case_id"] = "U49"
        args.offline_report.write_text(json.dumps(offline), encoding="utf-8")

    def forbidden(_settings):
        pytest.fail(
            "Offline evidence must be verified before constructing the live client"
        )

    monkeypatch.setitem(cli["verify"].__globals__, "GeminiClient", forbidden)
    report, _ = cli["verify"](args, corpus, settings)
    assert report["blocker"] == "COMPATIBLE_PASSING_OFFLINE_REPORT_REQUIRED"
    assert (
        report["live_provider_calls"] == 0 and report["summary"]["not_evaluated"] == 50
    )
    assert report["full_run_gate"]["offline_evidence"] == status
    assert not report["full_run_gate"]["smoke_pass_bypassed"]


def test_offline_evidence_does_not_override_contract_gate(
    cli, benchmark_setup, monkeypatch
):
    corpus, args, settings, _ = benchmark_setup
    original = ev.compatibility
    monkeypatch.setattr(
        ev,
        "compatibility",
        lambda c: (
            original(c) | {"classification": "CONTRACT_GAP"}
            if c.case_id == "U07"
            else original(c)
        ),
    )
    report, _ = cli["verify"](args, corpus, settings)
    assert report["blocker"] == "UNRESOLVED_CONTRACT_COMPATIBILITY"
    assert report["live_provider_calls"] == 0
    assert not report["full_run_gate"]["smoke_pass_bypassed"]


@pytest.mark.parametrize(
    "flags",
    [
        ["--full", "--allow-without-smoke-pass", "--offline-report", "offline.json"],
        [
            "--live",
            "--smoke",
            "--allow-without-smoke-pass",
            "--offline-report",
            "offline.json",
        ],
        ["--live", "--full", "--allow-without-smoke-pass"],
        ["--live", "--full", "--offline-report", "offline.json"],
        [
            "--live",
            "--case",
            "U07",
            "--allow-without-smoke-pass",
            "--offline-report",
            "offline.json",
        ],
    ],
)
def test_benchmark_override_cli_requires_explicit_unambiguous_flags(
    cli, monkeypatch, flags
):
    monkeypatch.setattr(sys, "argv", ["verify-int10a-soc-business.py", *flags])
    with pytest.raises(SystemExit) as exc:
        cli["main"]()
    assert exc.value.code == 2
