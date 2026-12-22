import json
import runpy
from types import SimpleNamespace

import pytest

from soc_graphrag.core.config import PROJECT_ROOT
from soc_graphrag.core.llm_config import LLMSettings
from soc_graphrag.infrastructure.llm import ErrorCode, LLMError
from soc_graphrag.modules.query_understanding import business_evaluation as ev
from soc_graphrag.modules.query_understanding.output_diagnostics import diagnose
from soc_graphrag.modules.query_understanding.service import QueryUnderstandingService

FIXTURE = PROJECT_ROOT / "resources/query_understanding/soc_business_evaluation_v2.json"
CLI = PROJECT_ROOT / "scripts/verify-int10a-soc-business.py"


@pytest.fixture(scope="module")
def cases():
    return {case.case_id: case for case in ev.load_corpus(FIXTURE).cases}


def replay(case, mutate=lambda draft: None):
    response = case.oracle.model_dump(mode="json")
    mutate(response)
    captured = []
    result = QueryUnderstandingService(
        ev.OracleClient(json.dumps(response))
    ).understand(
        case.request,
        on_interpretation=captured.append,
    )
    scored = ev.evaluate(case, result)
    return scored, diagnose(case, captured[0] if captured else None, result, scored)


def test_locate_known_ungrounded_literal_in_u07(cases):
    def mutate(draft):
        draft["objectives"][1]["subjects"].append(
            {"kind": "LITERAL", "value_type": "USERNAME", "value": "EC.01"}
        )

    scored, info = replay(cases["U07"], mutate)
    assert scored["reason"] == "UNGROUNDED_LITERAL"
    assert scored["criteria"]["C04"] == "NOT_APPLICABLE"
    assert info["interpretation_before_validation"]["status"] == "READY"
    assert info["validation"]["literal_failure"] == {
        "code": "UNGROUNDED_LITERAL",
        "path": "objectives[1].subjects[1].value",
        "objective": "A2",
        "value_type": "USERNAME",
        "value": "EC.01",
        "redacted": False,
    }
    assert (
        info["objectives_after_validation"] is None
        and info["comparison_unavailable"] == "VALIDATOR_REJECTED"
    )
    preview = info["draft_comparison_unscored"]
    assert preview["criterion_failures"] == {}
    assert preview["objectives"][1]["extra_literals"][0]["value"] == "EC.01"


def test_masks_untrusted_goal_ids_constraints_and_literal(cases):
    hidden = (
        "Bearer credential-in-goal",
        "api_key_value",
        "fake_user_secret",
        "fake_scope",
        "unknown_role_secret",
        "custom_event_secret",
        "143c55b0-83f7-4395-8d12-f7aa2948cb0e",
    )

    def mutate(draft):
        first = draft["objectives"][0]
        first.update(
            goal=hidden[0],
            objective_id=hidden[1],
            subjects=[
                {"kind": "LITERAL", "value_type": "USERNAME", "value": hidden[2]}
            ],
        )
        first["constraints"].update(
            scope=hidden[3],
            relationship_role=hidden[4],
            source_event_type=hidden[5],
            source_id=hidden[6],
            start_ms=99999999,
        )
        second = draft["objectives"][1]
        second["depends_on"] = [hidden[1]]
        second["subjects"][0]["objective_id"] = hidden[1]

    _, info = replay(cases["U07"], mutate)
    failure = info["validation"]["literal_failure"]
    first = info["interpretation_before_validation"]["objectives"][0]
    assert failure["redacted"] and failure["value"] == first["subjects"][0]["value"]
    encoded = json.dumps(info)
    assert all(value not in encoded for value in (*hidden, "99999999"))
    assert first["goal"] == "WITHHELD" and first["objective"] == "A1"


def test_u34_explains_an_account_in_wrong_branch(cases):
    def mutate(draft):
        first, second = draft["objectives"]
        second["subjects"] = first["subjects"]
        draft["objectives"].reverse()

    scored, info = replay(cases["U34"], mutate)
    assert scored["actual_status"] == "READY"
    assert all(scored["criteria"][c] == "FAIL" for c in ("C04", "C05", "C06", "C07"))
    compar = info["comparison"]
    assert (
        compar["objectives"][1]["expected"] == "E2"
        and compar["objectives"][1]["actual"] == "A1"
    )
    assert compar["objectives"][1]["extra_literals"] == [
        {
            k: v
            for k, v in info["oracle_objectives"][0]["subjects"][0].items()
            if k != "kind"
        }
    ]
    assert all(
        value == [{"comparison_index": 1, "causes": ["LITERAL_MISMATCH"]}]
        for value in compar["criterion_failures"].values()
    )
    assert "jhall" not in json.dumps(info)
    assert (
        info["objectives_after_validation"][0]["constraints"]["scope"]
        == "TRUSTED_SELECTION"
    )


def test_u34_explains_decorative_dependency_separately(cases):
    def mutate(draft):
        draft["objectives"][1]["depends_on"] = [draft["objectives"][0]["objective_id"]]

    scored, info = replay(cases["U34"], mutate)
    assert scored["outcome"] == "FAIL"
    assert scored["reason"] == "DEPENDENCY_SUBJECT_MISMATCH"
    assert info["comparison_unavailable"] == "VALIDATOR_REJECTED"
    preview = info["draft_comparison_unscored"]
    assert preview["objectives"][1]["extra_dependencies"] == ["A1"]
    assert preview["criterion_failures"] == {}


def test_reports_missing_branch_and_constraint_detail(cases):
    def mutate(draft):
        draft["objectives"].pop(0)
        draft["objectives"][0]["constraints"]["status_id"] = 1

    _, info = replay(cases["U34"], mutate)
    rows = info["comparison"]["objectives"]
    assert rows[0] == {
        "expected": "E1",
        "actual": None,
        "difference": "MISSING_OBJECTIVE",
    }
    assert rows[1]["constraints"] == [
        {"field": "status_id", "expected": 2, "actual": 1}
    ]


@pytest.mark.parametrize("provider_error", [False, True])
def test_does_not_echo_malformed_or_provider_response(cases, provider_error):
    case = cases["U07"]
    captured = []

    class Client:
        def generate(self, *_args):
            if provider_error:
                raise LLMError(ErrorCode.API_FAILURE)
            return ev.OracleClient('{"unsafe_raw_payload":').generate(*_args)

    result = QueryUnderstandingService(Client()).understand(
        case.request, on_interpretation=captured.append
    )
    assert not captured
    info = diagnose(case, None, result, ev.evaluate(case, result))
    assert info["interpretation_before_validation"] is None
    assert "unsafe_raw_payload" not in json.dumps(info)
    assert info["comparison_unavailable"] == (
        "PROVIDER_ERROR" if provider_error else "DRAFT_NOT_PARSED"
    )


def test_diagnostic_capture_preserves_score_and_resolves_renamed_references(cases):
    def mutate(draft):
        seed, correlation = draft["objectives"]
        seed["objective_id"] = "custom-id"
        correlation.pop("depends_on")
        correlation["subjects"][0]["objective_id"] = "custom-id"
        draft["objectives"].reverse()

    row, info = replay(cases["U07"], mutate)
    assert all(row["criteria"][c] == "PASS" for c in ("C04", "C05", "C06", "C07"))
    assert info["comparison"]["criterion_failures"] == {}
    assert info["comparison"]["objectives"][1]["missing_references"] == []
    assert info["comparison"]["objectives"][1]["missing_dependencies"] == []
    assert "custom-id" not in json.dumps(info)


def test_verify_enables_diagnostic_in_offline_single_case_only():
    cli = runpy.run_path(str(CLI))
    corpus = ev.load_corpus(FIXTURE)
    args = SimpleNamespace(
        live=False,
        full=False,
        smoke=False,
        case="U34",
        review_file=None,
        reviewer=None,
        diagnose=True,
    )
    report, _ = cli["verify"](args, corpus, None)
    assert report["summary"]["requested"] == 1 and report["live_provider_calls"] == 0
    assert report["cases"][0]["diagnostics"]["validation"]["accepted"]
    args.diagnose = False
    baseline, _ = cli["verify"](args, corpus, None)
    assert "diagnostics" not in baseline["cases"][0]
    assert report["cases"][0]["criteria"] == baseline["cases"][0]["criteria"]


def test_live_mode_wiring_with_mock_client_calls_only_selected_case(cases, monkeypatch):
    cli = runpy.run_path(str(CLI))
    verify = cli["verify"]
    case = cases["U07"]
    requests = []

    class Client:
        def generate(self, system, text, schema):
            requests.append(json.loads(text)["question"])
            return ev.OracleClient(case.oracle.model_dump_json()).generate(
                system, text, schema
            )

    monkeypatch.setitem(verify.__globals__, "GeminiClient", lambda _settings: Client())
    args = SimpleNamespace(
        live=True, full=False, smoke=False, case="U07", reviewer=None, diagnose=True
    )
    settings = LLMSettings(_env_file=None, GEMINI_API_KEY="synthetic-test-credential")
    report, _ = verify(args, ev.load_corpus(FIXTURE), settings)
    assert requests == [case.request.question]
    assert (
        report["live_provider_calls"] == 1
    )  # One call to the mock passed in place of the live client.
    assert report["outcome"] == "PENDING_REVIEW"
    assert report["cases"][0]["diagnostics"]["validation"]["accepted"]
    assert "synthetic-test-credential" not in json.dumps(report)
