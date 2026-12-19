import json

import pytest
from test_int10a_fix04 import cases as cases
from test_int10a_fix04 import replay

from soc_graphrag.core.config import PROJECT_ROOT
from soc_graphrag.modules.query_understanding.business_evaluation import (
    UNIQUE_CLASS_EVENT_TYPES,
)
from soc_graphrag.modules.query_understanding.prompts import SYSTEM

MATCH_CRITERIA = ("C04", "C05", "C06", "C07")


@pytest.mark.parametrize(
    ("case_id", "class_uid", "event_type"),
    [
        ("U01", 2004, "alert"),
        ("U03", 4001, "flow"),
        ("U04", 4002, "http_request"),
        ("U19", 4003, "dns"),
    ],
)
def test_unique_class_filter_has_the_same_semantics(
    cases, case_id, class_uid, event_type
):
    def mutate(draft):
        c = draft["objectives"][0]["constraints"]
        c.pop("source_event_type")
        c["class_uid"] = class_uid

    scored, info = replay(cases[case_id], mutate)
    assert scored["actual_status"] == "READY"
    assert all(scored["criteria"][key] == "PASS" for key in MATCH_CRITERIA)
    assert info["comparison"]["criterion_failures"] == {}
    aligned = info["comparison"]["objectives"][0]
    assert aligned["constraints"] == []
    assert aligned["equivalent_event_selector"] == {
        "class_uid": class_uid,
        "source_event_type": event_type,
    }


def test_equivalence_is_symmetric(cases):
    case = cases["U04"]
    expected = case.oracle.objectives[0]
    class_constraints = expected.constraints.model_copy(
        update={"source_event_type": None, "class_uid": 4002}
    )
    variant = case.model_copy(
        update={
            "oracle": case.oracle.model_copy(
                update={
                    "objectives": (
                        expected.model_copy(update={"constraints": class_constraints}),
                    ),
                }
            )
        }
    )
    scored, info = replay(
        variant,
        lambda draft: draft["objectives"][0]["constraints"].update(
            class_uid=None,
            source_event_type="http_request",
        ),
    )
    assert all(scored["criteria"][key] == "PASS" for key in MATCH_CRITERIA)
    assert (
        info["comparison"]["objectives"][0]["equivalent_event_selector"]["class_uid"]
        == 4002
    )


def test_u07_replays_the_observed_seed_shape_but_requires_semantic_review(cases):
    def mutate(draft):
        draft["intent"] = "CORRELATE"
        draft["objectives"][0]["constraints"].update(
            class_uid=2004, source_event_type=None
        )
        draft["objectives"].reverse()

    scored, info = replay(cases["U07"], mutate)
    assert all(scored["criteria"][key] == "PASS" for key in ("C03", *MATCH_CRITERIA))
    assert scored["outcome"] == "PENDING_REVIEW"
    assert info["comparison"]["objectives"][0]["actual"] == "A2"
    assert info["comparison"]["objectives"][1]["missing_references"] == []


@pytest.mark.parametrize(
    ("broad_class", "copy_account"), [(True, False), (False, True), (True, True)]
)
def test_u34_requires_subtypes_and_keeps_account_local(
    cases, broad_class, copy_account
):
    def mutate(draft):
        success, failure = draft["objectives"]
        if broad_class:
            success["constraints"].update(
                class_uid=3002, source_event_type=None, status_id=1
            )
            failure["constraints"].update(
                class_uid=3002, source_event_type=None, status_id=2
            )
        if copy_account:
            failure["subjects"] = success["subjects"]

    scored, info = replay(cases["U34"], mutate)
    assert 3002 not in UNIQUE_CLASS_EVENT_TYPES
    assert (
        scored["actual_status"] == "READY" and scored["error_family"] == "MODEL_ERROR"
    )
    assert all(scored["criteria"][key] == "FAIL" for key in MATCH_CRITERIA)
    matches = info["comparison"]["objectives"]
    assert all("equivalent_event_selector" not in row for row in matches)
    if broad_class:
        assert any(
            c == {"field": "class_uid", "expected": None, "actual": 3002}
            for c in matches[1]["constraints"]
        )
        assert any(
            c == {"field": "source_event_type", "expected": "user_auth", "actual": None}
            for c in matches[1]["constraints"]
        )
    assert bool(matches[1]["extra_literals"]) is copy_account


def test_unique_class_never_excuses_a_missing_literal(cases):
    def mutate(draft):
        obj = draft["objectives"][0]
        obj["constraints"].update(class_uid=4002, source_event_type=None)
        obj["subjects"] = []

    scored, info = replay(cases["U04"], mutate)
    assert scored["criteria"]["C05"] == "FAIL"
    pair = info["comparison"]["objectives"][0]
    assert pair["constraints"] == [] and pair["missing_literals"]


def test_subtype_does_not_cover_a_requested_broad_class(cases):
    case = cases["U34"]
    first, second = case.oracle.objectives
    broad = second.model_copy(
        update={
            "constraints": second.constraints.model_copy(
                update={"class_uid": 3002, "source_event_type": None},
            )
        }
    )
    case = case.model_copy(
        update={"oracle": case.oracle.model_copy(update={"objectives": (first, broad)})}
    )
    scored, info = replay(
        case,
        lambda draft: draft["objectives"][1]["constraints"].update(
            class_uid=None,
            source_event_type="user_auth",
        ),
    )
    assert all(scored["criteria"][code] == "FAIL" for code in MATCH_CRITERIA)
    assert "equivalent_event_selector" not in info["comparison"]["objectives"][1]


def test_equivalent_event_selector_never_excuses_a_false_dependency(cases):
    def mutate(draft):
        seed, counterpart = draft["objectives"]
        seed["constraints"].update(class_uid=4003, source_event_type=None)
        seed["depends_on"] = [counterpart["objective_id"]]

    scored, info = replay(cases["U19"], mutate)
    assert scored["reason"] == "DEPENDENCY_CYCLE"
    assert info["comparison_unavailable"] == "VALIDATOR_REJECTED"


def test_prompt_prescribes_exact_subtypes_and_independent_filters(cases):
    assert "Use source_event_type for a specific event type" in SYSTEM
    assert "Assign subjects and filters to each objective separately" in SYSTEM
    assert "without sharing those subjects or event filters" in SYSTEM
    technical = PROJECT_ROOT / "resources/query_understanding/evaluation.json"
    questions = [c.request.question for c in cases.values()]
    questions.extend(c["question"] for c in json.loads(technical.read_bytes())["cases"])
    assert all(q.casefold() not in SYSTEM.casefold() for q in questions)
