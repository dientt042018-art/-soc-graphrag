import json
from hashlib import sha256
from types import SimpleNamespace
from uuid import uuid4

import pytest

from soc_graphrag.core.config import PROJECT_ROOT
from soc_graphrag.modules.evidence_access.graph import EventFilter, GraphQueryService
from soc_graphrag.modules.knowledge_graph import schema_v21 as schema
from soc_graphrag.modules.query_understanding import business_evaluation as ev
from soc_graphrag.modules.query_understanding.models import (
    Capability,
    QueryRequest,
    TimeWindow,
    TrustedContext,
)
from soc_graphrag.modules.query_understanding.prompts import build_prompt
from soc_graphrag.modules.query_understanding.service import QueryUnderstandingService
from soc_graphrag.modules.retrieval_planning import RetrievalPlanner

FIXTURE = PROJECT_ROOT / "resources/query_understanding/soc_business_evaluation_v2.json"
REVIEWS = PROJECT_ROOT / "docs/int10a_fixd_oracle_reviews.json"


@pytest.fixture(scope="module")
def cases():
    return {case.case_id: case for case in ev.load_corpus(FIXTURE).cases}


def replay(case, *, edit=None, request=None):
    draft = case.oracle.model_dump(mode="json")
    if edit:
        edit(draft)
    return QueryUnderstandingService(ev.OracleClient(json.dumps(draft))).understand(
        request or case.request
    )


def request_with(case, **updates):
    ctx = TrustedContext.model_validate(case.request.context.model_dump() | updates)
    return case.request.model_copy(update={"context": ctx})


@pytest.mark.parametrize("case_id", ["U15", "U28", "U37", "U40"])
def test_discovery_retains_scope_semantics_and_event_time(cases, case_id):
    case = cases[case_id]
    result = replay(case)
    entity, *events = result.objectives
    assert result.status == "READY" and result.request == case.request
    assert result.execution_order[0] == entity.objective_id
    assert entity.expected_output == "ENTITIES"
    assert (
        entity.constraints.start_ms
        is entity.constraints.end_ms
        is entity.constraints.scope
        is None
    )
    assert entity.subjects == case.oracle.objectives[0].subjects
    for event in events:
        assert (
            len(event.subjects) == 1
            and event.subjects[0].objective_id == entity.objective_id
        )
        assert event.subjects[0].result_type == "ENTITIES"
        assert (event.constraints.start_ms, event.constraints.end_ms) == (
            case.request.time.start_ms,
            case.request.time.end_ms,
        )
    assert ev.evaluate(case, result)["criteria"]["C05"] == "PASS"


@pytest.mark.parametrize(
    ("case_id", "value_type", "value"),
    [
        ("U43", "IP", "172.19.131.174"),
        ("U44", "USERNAME", "jhall"),
    ],
)
def test_observed_event_search_uses_authority_without_a_preselected_filter(
    cases, case_id, value_type, value
):
    case = cases[case_id]

    result = replay(case)
    assert result.status == "READY" and result.reason is None
    (objective,) = result.objectives
    (subject,) = objective.subjects
    assert (subject.value_type, subject.value) == (value_type, value)
    assert objective.expected_output == "EVENTS"
    assert objective.constraints.source_id is objective.constraints.scope is None
    assert ev.evaluate(case, result)["outcome"] == "PASS"


def test_allowlist_survives_without_inventing_single_scope(cases):
    case = cases["U28"]
    scope = cases["U22"].request.context.selected_scope
    other = cases["U24"].request.context.selected_scope
    request = request_with(case, allowed_scopes=(scope, other))
    result = replay(case, request=request)
    assert result.status == "READY" and result.objectives[0].constraints.scope is None
    assert result.request.context.allowed_scopes == (scope, other)
    system, text = build_prompt(request)
    assert "Entity pivot for a request for all observed events" in system
    assert json.loads(text)["selection"]["has_identity_scope_allowlist"] is True
    assert scope not in text and other not in text
    selected = replay(
        case,
        request=request_with(case, allowed_scopes=(scope, other), selected_scope=scope),
    )
    assert (
        selected.status == "READY" and selected.objectives[0].constraints.scope == scope
    )


def test_discovery_does_not_accept_source_limited_or_outside_scope(cases):
    case = cases["U28"]
    sid = uuid4()
    limited = request_with(case, allow_all_sources=False, allowed_source_ids=(sid,))
    filtered = request_with(case, selected_source_id=sid)
    planner = RetrievalPlanner()
    for scoped in (limited, filtered):
        result = replay(case, request=scoped)
        assert result.status == "READY"
        assert planner.plan(result).reason == "ENTITY_DISCOVERY_REQUIRES_UNSCOPED_SOURCE_ACCESS"
    denied = request_with(case, capabilities=frozenset({Capability.FIND_EVENTS}))
    assert planner.plan(replay(case, request=denied)).reason == "REQUIRED_OPERATION_NOT_AUTHORIZED"
    scope = cases["U22"].request.context.selected_scope
    wrong = cases["U24"].request.context.selected_scope
    lookup = request_with(case, allowed_scopes=(scope,), selected_scope=scope)
    result = replay(
        case,
        request=lookup,
        edit=lambda d: d["objectives"][0]["constraints"].update(scope=wrong),
    )
    assert result.reason == "SCOPE_OUTSIDE_CONTEXT"


def test_rejects_value_type_mix_and_fabricated_id(cases):
    case = cases["U28"]
    mixed = replay(
        case,
        edit=lambda d: d["objectives"][0]["constraints"].update(entity_type="Device"),
    )
    assert mixed.reason == "ENTITY_VALUE_TYPE_MISMATCH"
    fabricated = replay(
        case, edit=lambda d: d["objectives"][0]["subjects"][0].update(value="other")
    )
    assert fabricated.reason == "UNGROUNDED_LITERAL"
    pivot = cases["U37"]
    denied = request_with(
        pivot,
        capabilities=frozenset({Capability.FIND_ENTITIES, Capability.FIND_EVENTS}),
    )
    planner = RetrievalPlanner()
    assert planner.plan(replay(pivot, request=denied)).reason == "REQUIRED_OPERATION_NOT_AUTHORIZED"
    exists = replay(
        pivot,
        request=denied,
        edit=lambda d: d["objectives"][1].update(expected_output="EXISTS"),
    )
    assert exists.status == "READY"
    assert planner.plan(exists).reason == "REQUIRED_OPERATION_NOT_AUTHORIZED"


def test_rejects_temporal_rewrite_and_entity_only_time(cases):
    case = cases["U15"]
    start = case.request.time.start_ms
    conflicting = replay(
        case,
        edit=lambda d: d["objectives"][1]["constraints"].update(start_ms=start - 1),
    )
    assert conflicting.reason == "TIME_OUTSIDE_REQUEST"
    moved = replay(
        case, edit=lambda d: d["objectives"][0]["constraints"].update(start_ms=start)
    )
    assert moved.reason == "UNSUPPORTED_CAPABILITY"
    entity = cases["U28"]
    timed = entity.request.model_copy(update={"time": TimeWindow(start_ms=start)})
    assert replay(entity, request=timed).reason == "TIME_REQUIRED"


def test_textual_time_is_bound_only_to_the_requested_pivot_branch(cases):
    case = cases["U15"]
    stamp = "2022-01-24T03:50:00Z"
    ip = case.oracle.objectives[0].subjects[0].value
    request = QueryRequest(
        question=f"Find entities for IP {ip}, alerts linked to them since {stamp}, and all their linked web requests.",
        context=case.request.context,
    )
    start = case.request.time.start_ms

    def bind(draft):
        draft["objectives"][1]["constraints"]["start_ms"] = start

    result = replay(case, request=request, edit=bind)
    assert result.status == "READY"
    assert [o.constraints.start_ms for o in result.objectives] == [None, start, None]
    assert replay(case, request=request).reason == "TIME_REQUIRED"


def test_offline_review_ledger_has_evidence_and_pending_requires_review(cases):
    corpus = ev.load_corpus(FIXTURE)
    ledger = ev.load_oracle_reviews(
        REVIEWS, corpus, sha256(FIXTURE.read_bytes()).hexdigest()
    )
    reviewed = ev.evaluate(cases["U28"], replay(cases["U28"]), ledger)
    assert reviewed["outcome"] == "PASS"
    assert reviewed["manual_review"]["case_id"] == "U28"
    assert reviewed["manual_review"]["result_sha256"] == reviewed["result_sha256"]
    assert reviewed["manual_review"]["rationale"]
    for case_id in ("U15", "U16", "U37", "U40"):
        case = cases[case_id]
        result = replay(case)
        assert ev.evaluate(case, result)["outcome"] == "PENDING_REVIEW"
        reviewed = ev.evaluate(case, result, ledger)
        assert reviewed["outcome"] == "PASS"
        assert reviewed["manual_review"]["case_id"] == case_id
        assert reviewed["manual_review"]["result_sha256"] == reviewed["result_sha256"]
        assert reviewed["manual_review"]["rationale"]


def test_offline_review_ledger_rejects_wrong_corpus_or_stale_result(cases, tmp_path):
    corpus = ev.load_corpus(FIXTURE)
    with pytest.raises(ValueError, match="approved corpus"):
        ev.load_oracle_reviews(REVIEWS, corpus, "a" * 64)
    data = json.loads(REVIEWS.read_bytes())
    data["reviews"][0]["result_sha256"] = "a" * 64
    stale = tmp_path / "reviews.json"
    stale.write_text(json.dumps(data), encoding="utf-8")
    reader = ev.load_oracle_reviews(stale, corpus, data["corpus_sha256"])
    case = cases[data["reviews"][0]["case_id"]]
    outcome = ev.evaluate(case, replay(case), reader)
    assert outcome["outcome"] == "FAIL" and outcome["error_family"] == "EVALUATOR_ERROR"


def test_reader_returns_distinct_ids_and_expands_by_id_with_time(monkeypatch, cases):
    case = cases["U40"]
    ctx = case.request.context
    env = str(ctx.environment_id)
    provenance = "a" * 64
    service = SimpleNamespace(
        target=SimpleNamespace(driver=None),
        replay_plan=SimpleNamespace(environment_id=env, provenance_sha256=provenance),
    )
    graph = GraphQueryService(service, ctx.graph_target_id, ctx.environment_id)
    rows = []
    for host in ("one", "two", "outside"):
        entity_env = env if host != "outside" else str(uuid4())
        scope = f"ds02:{entity_env}:{provenance}:host-account-label:{host}"
        identity = (
            entity_env,
            "Account",
            "OBSERVED_LABEL",
            scope,
            "observed_username",
            "jhall",
        )
        eid = schema.entity_id(*identity)
        props = dict(
            zip(
                (
                    "environment_id",
                    "entity_type",
                    "identity_semantics",
                    "identity_scope",
                    "identity_kind",
                    "identity_value",
                ),
                identity,
            )
        ) | {"entity_id": eid, "username": "jhall"}
        rows.append({"labels": ["Entity", "Account"], "props": props})
    queries = []
    start, end = case.request.time.start_ms, case.request.time.end_ms

    def backend(_tx, query, **p):
        queries.append(query)
        assert "n.environment_id=$env" in query
        visible = [r for r in rows if r["props"]["environment_id"] == env]
        if query.startswith("MATCH (n:Entity) WHERE"):
            assert (
                "n.identity_value=$value" in query
                and "n.identity_scope=$scope" in query
            )
            assert p["kind"] == "Account" and p["value"] == "jhall"
            return [
                r
                for r in visible
                if p["scope"] is None or r["props"]["identity_scope"] == p["scope"]
            ]
        if query.startswith("MATCH (n:Entity {entity_id:$id})"):
            return [r for r in visible if r["props"]["entity_id"] == p["id"]]
        assert "e.environment_id=$env" in query and "n:Entity {entity_id:$id}" in query
        assert (
            "e.record_time_ms >= $start_ms" in query
            and "e.record_time_ms <= $end_ms" in query
        )
        assert (p["start_ms"], p["end_ms"], p["ip"], p["account"]) == (
            start,
            end,
            None,
            None,
        )
        return [{"entity_id": p["id"]}]

    monkeypatch.setattr(graph, "_rows", backend)
    monkeypatch.setattr(graph, "_read", lambda fn: fn(None))
    monkeypatch.setattr(graph, "_event", lambda row: row)
    entity, event = replay(case).objectives
    page = graph.entities(
        entity_type=entity.constraints.entity_type, value=entity.subjects[0].value
    )
    assert len(page["items"]) == 2
    filters = EventFilter(
        source_event_type=event.constraints.source_event_type,
        start_ms=event.constraints.start_ms,
        end_ms=event.constraints.end_ms,
    )
    ids = {item["props"]["entity_id"] for item in page["items"]}
    assert len(ids) == 2 and rows[-1]["props"]["entity_id"] not in ids
    for item in page["items"]:
        props = item["props"]
        assert provenance in props["identity_scope"]
        scoped = graph.entities(
            entity_type="Account", value="jhall", scope=props["identity_scope"]
        )
        assert scoped["items"] == [item]
        expanded = graph.expand_entity(props["entity_id"], filters=filters)
        assert expanded["seed"] == item and expanded["items"] == [
            {"entity_id": props["entity_id"]}
        ]
    with pytest.raises(schema.SchemaV21Error, match="environment"):
        graph.entities(
            entity_type="Account",
            value="jhall",
            scope=rows[-1]["props"]["identity_scope"],
        )
    with pytest.raises(schema.SchemaV21Error, match="provenance"):
        graph.entities(
            entity_type="Account",
            value="jhall",
            scope=f"ds02:{env}:{'b' * 64}:host-account-label:one",
        )
