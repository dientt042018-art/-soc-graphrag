import json
import runpy
from dataclasses import replace
from uuid import uuid4

import pytest
from test_int09c_evidence_retrieval import case as case
from test_int09c_evidence_retrieval import engine as engine
from test_int09c_evidence_retrieval import graph as graph
from test_int09c_evidence_retrieval import service as service
from test_int09c_evidence_retrieval import setup as setup
from test_int09c_evidence_retrieval import valid_report as valid_report
from test_int10a_query_understanding import literal, objective, ready, reference, run
from test_kg_int01c import Rows

from soc_graphrag.core.config import PROJECT_ROOT
from soc_graphrag.modules.graph_retrieval import (
    ExecutionResult,
    RetrievalBudget,
    RetrievalExecutor,
    RetrievalPlanner,
)
from soc_graphrag.modules.graph_retrieval.retrieval import (
    CorrelateEvent,
    ExpandEntity,
    FindEntities,
    FindEvents,
    GetEvent,
    InspectEvidence,
    ObservationSelection,
)
from soc_graphrag.modules.graph_retrieval.service import RetrievalService
from soc_graphrag.modules.graphrag.query_models import (
    Mode,
    QueryRequest,
    TimeWindow,
    TrustedContext,
)


class Spy:
    def __init__(self, service, transform=None):
        self.context = service.context.copy()
        self.calls = []
        self.service = service
        self.transform = transform

    def retrieve(self, request):
        self.calls.append(request)
        bundle = self.service.retrieve(request)
        return self.transform(request, bundle) if self.transform else bundle


def prepare(
    service,
    *objectives,
    budget=None,
    question="Show evidence",
    time=None,
    **authority,
):
    context = TrustedContext.model_validate(
        {
            "environment_id": service.context["environment_id"],
            "graph_target_id": service.context["target_id"],
            "allow_all_sources": True,
            "mode": Mode.QUERY,
        }
        | authority
    )
    query = run(
        ready(*objectives),
        QueryRequest(question=question, context=context, time=time),
    )
    result = RetrievalPlanner(budget).plan(query)
    assert result.status == "READY", (query.reason, result.reason)
    return result.plan, query


def execute(service, *objectives, budget=None, **kwargs):
    plan, query = prepare(service, *objectives, budget=budget, **kwargs)
    return RetrievalExecutor(service, budget=budget).execute(plan, query)


def test_retrieval_service_preserves_scoped_execution(service, graph):
    event = service.retrieve(GetEvent(next(iter(graph[4])))).data["events"][0]["props"]
    budget = RetrievalBudget(page_size=1)
    plan, query = prepare(
        service,
        objective(subjects=[literal("jhall", "USERNAME")]),
        budget=budget,
        question="Find events observing account jhall.",
        allow_all_sources=False,
        allowed_source_ids=(event["source_id"],),
        allowed_scopes=(event["host_scope"], event["account_observation_scope"]),
    )
    direct = Spy(service)
    unified = Spy(service)
    expected = RetrievalExecutor(direct, budget=budget).execute(plan, query)
    planned, execution = RetrievalService(unified).execute(query, budget=budget)
    assert planned.plan == plan
    assert execution == expected
    assert execution.status == "COMPLETE"
    assert unified.calls == direct.calls
    assert unified.calls
    assert all(
        isinstance(request, FindEvents)
        and request.filters.source_id == event["source_id"]
        and request.filters.scopes
        == (event["host_scope"], event["account_observation_scope"])
        for request in unified.calls
    )


def test_retrieval_service_preserves_planner_rejection(service):
    _, query = prepare(service, objective(), objective("second", expected="COUNT"))
    budget = RetrievalBudget(max_objectives=1)
    spy = Spy(service)
    planned, execution = RetrievalService(spy).execute(query, budget=budget)
    assert planned == RetrievalPlanner(budget).plan(query)
    assert planned.reason == "RETRIEVAL_OBJECTIVE_BUDGET_EXCEEDED"
    assert execution is None
    assert spy.calls == []


def test_paged_reads_and_exact_aggregate(service, graph):
    spy = Spy(service)
    budget = RetrievalBudget(page_size=1)
    result = execute(spy, objective(), objective("b", expected="COUNT"), budget=budget)
    assert result.status == "COMPLETE", result
    assert [r.offset for r in spy.calls if isinstance(r, FindEvents)] == [0, 1, 2]
    assert result.budget.tool_calls == 4 and result.budget.llm_calls == 0
    assert result.objectives[1].exact_count == 3
    assert set(result.evidence_set.events) == graph[4] | {graph[5]}
    assert set(result.evidence_set.events) == set(result.evidence_set.provenance)
    assert ExecutionResult.model_validate_json(result.model_dump_json()) == result


def test_observed_search_and_count_use_intersection_of_authorized_sets(service, graph):
    scoped_id = next(iter(graph[4]))
    scoped = service.retrieve(GetEvent(scoped_id)).data["events"][0]["props"]
    scopes = (scoped["host_scope"], scoped["account_observation_scope"])
    sources = (scoped["source_id"], str(uuid4()))
    subjects = [literal("jhall", "USERNAME")]
    spy = Spy(service)
    result = execute(
        spy,
        objective(subjects=subjects),
        objective("count", expected="COUNT", subjects=subjects),
        question="Find and count events observing account jhall.",
        allow_all_sources=False,
        allowed_source_ids=sources,
        allowed_scopes=scopes,
    )
    assert result.status == "COMPLETE"
    assert set(result.evidence_set.events) == graph[4]
    assert result.objectives[1].exact_count == len(graph[4])
    assert len(spy.calls) == 2
    assert all(
        call.filters.source_ids == sources and call.filters.scopes == scopes
        for call in spy.calls
    )

    outside = execute(
        service,
        objective(subjects=subjects),
        question="Find events observing account jhall.",
        allow_all_sources=False,
        allowed_source_ids=(str(uuid4()), str(uuid4())),
        allowed_scopes=scopes,
    )
    assert outside.status == "COMPLETE" and not outside.evidence_set.events

    unfiltered = execute(
        service,
        objective(subjects=subjects),
        question="Find events observing account jhall.",
    )
    assert unfiltered.status == "COMPLETE"
    assert set(unfiltered.evidence_set.events) == graph[4] | {graph[5]}


@pytest.mark.parametrize(
    "output,request_type",
    [("OBSERVATIONS", GetEvent), ("EVIDENCE_DETAILS", InspectEvidence)],
)
def test_event_binding_and_lineage(service, graph, output, request_type):
    spy = Spy(service)
    result = execute(
        spy,
        objective(),
        objective("b", subjects=[reference()], expected=output),
    )
    assert result.status == "COMPLETE", result
    ids = graph[4] | {graph[5]}
    assert {r.record_id for r in spy.calls if isinstance(r, request_type)} == ids
    assert set(result.evidence_set.events) == ids and result.evidence_set.observations
    assert result.evidence_set.relationships and not result.evidence_set.correlations
    assert {r.key for r in result.objectives[1].evidence if r.kind == "events"} == ids
    for rid in ids:
        provenance = result.evidence_set.provenance[rid]
        assert (
            provenance["raw_references"]
            == service.retrieve(GetEvent(rid)).provenance[rid]["raw_references"]
        )
        if output == "EVIDENCE_DETAILS":
            assert (
                result.evidence_set.normalized[rid]["payload_sha256"]
                == provenance["payload_sha256"]
            )
    assert all(
        r.raw_ordinal is None for r in spy.calls if isinstance(r, InspectEvidence)
    )


def test_partial_dependency_uses_verified_seeds_and_budget(service):
    spy = Spy(service)
    budget = RetrievalBudget(page_size=1, max_tool_calls=3)

    def unavailable(request, bundle):
        if isinstance(request, FindEvents) and request.offset == 1:
            raise OSError("fixture outage")
        return bundle

    spy.transform = unavailable
    result = execute(
        spy,
        objective(),
        objective("b", subjects=[reference()], depends=["a"], expected="OBSERVATIONS"),
        budget=budget,
    )
    assert result.status == "PARTIAL"
    assert [r.status for r in result.steps] == ["PARTIAL", "PARTIAL"]
    assert "DEPENDENCY_PARTIAL" in result.steps[1].diagnostics
    assert len(result.evidence_set.events) == 1 and len(spy.calls) == 3


@pytest.mark.parametrize(
    ("present", "outage", "expected"),
    [(True, False, "TRUE"), (False, False, "FALSE"), (True, True, "UNKNOWN")],
)
def test_exists(service, present, outage, expected):
    def transform(request, bundle):
        if outage:
            raise OSError("fixture outage")
        return bundle

    fields = {} if present else {"source_event_type": "dns"}
    result = execute(
        Spy(service, transform), objective(fields=fields, expected="EXISTS")
    )
    assert result.objectives[0].exists == expected
    assert result.objectives[0].exact_count is None


def test_invalid_plan_and_target_stop_before_tool_call(service):
    spy = Spy(service)
    plan, query = prepare(spy, objective())
    result = RetrievalExecutor(spy).execute(
        plan.model_copy(update={"steps": ()}), query
    )
    assert result.diagnostics == ("PLAN_VERIFICATION_FAILED",)
    spy.context["target_id"] = str(uuid4())
    result = RetrievalExecutor(spy).execute(plan, query)
    assert result.status == "BLOCKED" and result.diagnostics == (
        "TARGET_CONTEXT_MISMATCH",
    )
    assert not spy.calls


@pytest.mark.parametrize("change", ("context", "objective", "budget", "dependency"))
def test_direct_executor_rejects_mismatched_plan_before_reads(service, change):
    spy = Spy(service)
    plan, query = prepare(
        spy,
        objective(),
        objective("b", subjects=[reference()], expected="OBSERVATIONS"),
    )
    first, second = plan.steps
    budget = RetrievalBudget()
    if change == "context":
        plan = plan.model_copy(
            update={
                "context": plan.context.model_copy(update={"graph_target_id": uuid4()})
            }
        )
    elif change == "objective":
        first = first.model_copy(update={"objective_id": "other"})
        plan = plan.model_copy(update={"steps": (first, second)})
    elif change == "budget":
        budget = RetrievalBudget(max_objectives=1)
    else:
        binding = second.input_bindings[0].model_copy(
            update={"upstream_step_id": "missing"}
        )
        second = second.model_copy(update={"input_bindings": (binding,)})
        plan = plan.model_copy(update={"steps": (first, second)})

    result = RetrievalExecutor(spy, budget=budget).execute(plan, query)
    assert result.status == "BLOCKED"
    assert result.diagnostics == ("PLAN_VERIFICATION_FAILED",)
    assert result.budget.tool_calls == 0 and not spy.calls


def test_scope_guard_prevents_restricted_detail_call(service, graph):
    rid = sorted(graph[4])[0]
    props = service.retrieve(GetEvent(rid)).data["events"][0]["props"]
    scope = props["host_scope"]
    spy = Spy(service)
    result = execute(
        spy,
        objective(),
        objective(
            "b", subjects=[reference()], depends=["a"], expected="EVIDENCE_DETAILS"
        ),
        selected_scope=scope,
        allowed_scopes=(scope,),
    )
    assert result.steps[0].status == "COMPLETE", result
    assert result.steps[1].status == "BLOCKED" and result.steps[1].tool_calls == 0
    assert len(spy.calls) == 1


@pytest.fixture
def scoped_reads(graph, monkeypatch):
    driver = graph[1]
    original = driver.run
    queries = []

    def read(cypher, **params):
        if (
            not cypher.startswith("MATCH (e:Event {record_id:$id}) WHERE")
            or "e.source_id=$source_id" not in cypher
        ):
            return original(cypher, **params)
        queries.append(cypher)
        assert (
            "$scope IN [e.host_scope,e.sensor_scope,e.account_observation_scope]"
            in cypher
        )
        assert "properties(n)" not in cypher
        matches = [
            node
            for node in driver.nodes
            if node["props"].get("record_id") == params["id"]
            and node["props"]["environment_id"] == params["env"]
            and node["props"]["source_id"] == params["source_id"]
            and params["scope"]
            in (
                node["props"].get(k)
                for k in ("host_scope", "sensor_scope", "account_observation_scope")
            )
        ]
        if "RETURN e.projection_fingerprint" in cypher:
            return Rows(
                {"fingerprint": n["props"]["projection_fingerprint"]} for n in matches
            )
        assert (
            "AND properties(e)=$props" in cypher and "n.identity_scope=$scope" in cypher
        )
        if not matches or matches[0]["props"] != params["props"]:
            return Rows()
        ids = {
            n["props"]["entity_id"]
            for n in driver.nodes
            if "Entity" in n["labels"]
            and n["props"]["environment_id"] == params["env"]
            and n["props"]["identity_scope"] == params["scope"]
        }
        links = [
            {k: e[k] for k in ("type", "entity_id", "props")}
            for e in driver.edges
            if e["record_id"] == params["id"] and e["entity_id"] in ids
        ]
        return Rows(links or [{"type": None, "entity_id": None, "props": None}])

    monkeypatch.setattr(driver, "run", read)
    return queries


def test_host_scoped_observations_exclude_account_entity(service, graph, scoped_reads):
    rid = sorted(graph[4])[0]
    original = service.retrieve(GetEvent(rid))
    props = original.data["events"][0]["props"]
    account_ids = {
        n["props"]["entity_id"]
        for n in original.data["entities"]
        if "Account" in n["labels"]
    }
    assert account_ids and props["account_observation_scope"] != props["host_scope"]
    spy = Spy(service)
    result = execute(
        spy,
        objective(),
        objective("b", subjects=[reference()], depends=["a"], expected="OBSERVATIONS"),
        allowed_scopes=(props["host_scope"],),
        selected_scope=props["host_scope"],
    )
    assert result.status == "COMPLETE", result
    assert len(scoped_reads) == 4
    assert result.steps[1].observation_scope == props["host_scope"]
    assert not result.evidence_set.entities and not result.evidence_set.relationships
    observations = [r["observation"] for r in result.evidence_set.observations.values()]
    assert any(row["role"] == "SOURCE_IP" for row in observations)
    assert not any(row["entity_id"] in account_ids for row in observations)
    assert result.evidence_set.provenance[rid] == original.provenance[rid]
    assert service.retrieve(GetEvent(rid)).data == original.data


def test_scoped_observations_require_seed_and_ack(service, graph, scoped_reads):
    rid = sorted(graph[4])[0]
    props = service.retrieve(GetEvent(rid)).data["events"][0]["props"]
    pin = ObservationSelection(
        props["host_scope"], props["source_id"], props["projection_fingerprint"]
    )
    no_seed = service.retrieve(GetEvent(graph[5], pin))
    assert (
        no_seed.status == "UNAVAILABLE"
        and no_seed.metadata["reason"] == "SCOPED_OBSERVATIONS_NOT_AVAILABLE"
    )
    assert not any(no_seed.data.values()) and not no_seed.provenance
    with graph[2].connect(immediate=True) as conn:
        conn.execute("DELETE FROM graph_projection_state WHERE event_id=?", (rid,))
    no_ack = service.retrieve(GetEvent(rid, pin))
    assert (
        no_ack.status == "ERROR"
        and not any(no_ack.data.values())
        and not no_ack.provenance
    )
    assert len(scoped_reads) == 2 and all(
        "OPTIONAL MATCH" not in q for q in scoped_reads
    )


def test_bundle_authority_violation_aborts_other_steps(service, graph):
    unauthorized = service.retrieve(GetEvent(graph[5])).data["events"][0]["props"][
        "source_id"
    ]
    selected = next(
        (
            node["props"]["source_id"]
            for node in graph[1].nodes
            if "Event" in node["labels"] and node["props"]["source_id"] != unauthorized
        ),
        None,
    )
    selected = selected or str(uuid4())

    def transform(req, original):
        broad = service.retrieve(FindEvents(limit=req.limit))
        return replace(broad, request=original.request)

    spy = Spy(service, transform)
    result = execute(
        spy,
        objective(),
        objective("b", expected="COUNT"),
        allow_all_sources=False,
        selected_source_id=selected,
        allowed_source_ids=(selected,),
    )
    assert result.status == "FAILED" and result.diagnostics == (
        "EVENT_OUTSIDE_AUTHORITY",
    )
    assert result.steps[1].status == "SKIPPED" and len(spy.calls) == 1
    assert not result.evidence_set.events


def test_duplicate_page_marks_incomplete(service):
    def repeat(req, bundle):
        if req.offset:
            first = service.retrieve(FindEvents(req.filters, req.limit))
            return replace(bundle, data=first.data, provenance=first.provenance)
        return bundle

    result = execute(
        Spy(service, repeat), objective(), budget=RetrievalBudget(page_size=1)
    )
    assert result.status == "PARTIAL" and len(result.evidence_set.events) == 1
    assert result.steps[0].diagnostics == ("DUPLICATE_ACROSS_PAGES",)


def test_entity_discovery_binds_verified_id_scope_and_time(service, graph, monkeypatch):
    driver = graph[1]
    original = driver.run
    entity = next(n for n in driver.nodes if "Account" in n["labels"])
    scope = entity["props"]["identity_scope"]

    def query(cypher, **params):
        if cypher.startswith("MATCH (n:Entity) WHERE"):
            assert params["kind"] == "Account" and params["scope"] == scope
            return Rows([entity])
        return original(cypher, **params)

    monkeypatch.setattr(driver, "run", query)
    spy = Spy(service)
    result = execute(
        spy,
        objective("accounts", fields={"entity_type": "Account"}, expected="ENTITIES"),
        objective(
            "events",
            fields={"start_ms": 1642723200000, "end_ms": 1642723200000},
            subjects=[reference("accounts")],
            depends=["accounts"],
        ),
        allowed_scopes=(scope,),
        time=TimeWindow(start_ms=1642723200000, end_ms=1642723200000),
    )
    assert result.status == "COMPLETE", result
    search, expansion = spy.calls
    assert isinstance(search, FindEntities) and search.scope == scope
    assert isinstance(expansion, ExpandEntity) and expansion.entity_id == graph[3]
    assert (
        expansion.filters.scope == scope
        and expansion.filters.start_ms == expansion.filters.end_ms == 1642723200000
    )
    assert result.evidence_set.entities.keys() == {graph[3]}
    assert result.evidence_set.events.keys() == graph[4]


@pytest.mark.parametrize(
    ("insufficient", "status"), [(0, "UNMATCHED"), (1, "UNCHECKED")]
)
def test_correlation_empty_vs_incomplete(
    service, graph, monkeypatch, insufficient, status
):
    props = service.retrieve(GetEvent(sorted(graph[4])[0])).data["events"][0]["props"]
    scope = props["host_scope"]

    def correlate(rid, rule):
        assert rule == "EC.03-O"
        return {
            "status": "NO_MATCH_IN_RETRIEVED_CANDIDATES",
            "seed": graph[0].event(rid)["event"],
            "matches": [],
            "rule_version": "fixture",
            "evaluated_candidates": insufficient,
            "candidate_outcomes": {"INSUFFICIENT": insufficient},
            "truncated": False,
        }

    monkeypatch.setattr(graph[0], "correlate", correlate)
    spy = Spy(service)
    result = execute(
        spy,
        objective(fields={"source_event_type": "ssh_login_accepted"}),
        objective(
            "correlated",
            fields={"correlation_rule": "EC.03-O"},
            subjects=[reference()],
            depends=["a"],
            expected="CORRELATIONS",
        ),
        allowed_scopes=(scope,),
        selected_scope=scope,
        mode=Mode.INVESTIGATION,
    )
    assert result.status == ("PARTIAL" if insufficient else "COMPLETE"), result
    assert {r.record_id for r in spy.calls if isinstance(r, CorrelateEvent)} == graph[4]
    assert {s.status for s in result.steps[1].correlation_seeds} == {status}
    assert not result.evidence_set.relationships


def test_conflicting_provenance_is_rejected_without_overwrite(service):
    def conflicting(_req, bundle):
        if isinstance(_req, GetEvent):
            pin = bundle.provenance[_req.record_id]
            pin["raw_references"][0]["payload_sha256"] = "e" * 64
        return bundle

    spy = Spy(service, conflicting)
    result = execute(
        spy,
        objective(),
        objective("b", subjects=[reference()], depends=["a"], expected="OBSERVATIONS"),
    )
    assert result.status == "FAILED" and result.diagnostics == ("CONFLICTING_EVIDENCE",)
    assert len(spy.calls) == 2 and not result.evidence_set.relationships
    assert all(
        p["raw_references"][0]["payload_sha256"] != "e" * 64
        for p in result.evidence_set.provenance.values()
    )


def test_tool_budget_stops_calls_and_keeps_aggregates_unknown(service):
    spy = Spy(service)
    result = execute(
        spy,
        objective(),
        objective("b", expected="COUNT"),
        budget=RetrievalBudget(page_size=1, max_tool_calls=2),
    )
    assert (
        result.status == "PARTIAL" and result.budget.tool_calls == len(spy.calls) == 2
    )
    assert [s.status for s in result.steps] == ["PARTIAL", "BLOCKED"]
    assert (
        result.objectives[1].exact_count is None
        and not result.evidence_set.aggregations
    )


def test_independent_step_continues_after_failed_dependency(service):
    def unavailable(req, bundle):
        if isinstance(req, FindEvents):
            raise OSError("fixture outage")
        return bundle

    result = execute(
        Spy(service, unavailable),
        objective(),
        objective("b", expected="OBSERVATIONS", subjects=[reference()], depends=["a"]),
        objective("c", expected="COUNT"),
    )
    assert {step.objective_id: step.status for step in result.steps} == {
        "a": "FAILED",
        "b": "SKIPPED",
        "c": "COMPLETE",
    }
    assert next(s for s in result.steps if s.objective_id == "b").tool_calls == 0
    assert next(o for o in result.objectives if o.objective_id == "c").exact_count == 3


def test_seed_cap_keeps_unchecked_seeds_visible(service):
    result = execute(
        Spy(service),
        objective(),
        objective("b", expected="OBSERVATIONS", subjects=[reference()], depends=["a"]),
        budget=RetrievalBudget(max_seed_ids=1),
    )
    assert result.status == "PARTIAL" and result.steps[1].tool_calls == 1
    assert result.steps[1].uncovered_seeds == 2
    assert "SEED_BUDGET_EXHAUSTED" in result.steps[1].diagnostics


def benchmark_baseline(service, graph):
    records = graph[4] | {graph[5]}
    details = {rid: service.retrieve(GetEvent(rid)) for rid in records}
    return {
        "record_ids": {rid: rid for rid in records},
        "graph": {
            "fingerprints": {
                rid: b.provenance[rid]["projection_fingerprint"]
                for rid, b in details.items()
            },
            "entity_ids": {
                e["props"]["entity_id"]
                for b in details.values()
                for e in b.data["entities"]
            },
            "relationship_ids": {
                e["props"]["rel_id"]
                for b in details.values()
                for e in b.data["relationships"]
            },
        },
    }


def test_runtime_benchmark_compares_membership_and_exact_counts_on_fixture(
    service, graph
):
    verify = runpy.run_path(
        str(PROJECT_ROOT / "scripts/verify-int10c-retrieval-execution.py")
    )
    baseline = benchmark_baseline(service, graph)
    plan, query = prepare(service, objective(), objective("b", expected="COUNT"))
    execution = RetrievalExecutor(service).execute(plan, query)
    comparator = verify["Benchmark"](service, baseline)
    assert all(
        r["matches"] and r["expected_members"] == 3
        for r in comparator.compare(plan, execution).values()
    )
    wrong = execution.objectives[1].model_copy(update={"exact_count": 2})
    result = comparator.compare(
        plan,
        execution.model_copy(update={"objectives": (execution.objectives[0], wrong)}),
    )
    assert not result["b"]["matches"]


@pytest.mark.parametrize("occurrences", [1, 2])
def test_runtime_benchmark_uses_projected_alert_occurrences(
    service, graph, monkeypatch, occurrences
):
    verify = runpy.run_path(
        str(PROJECT_ROOT / "scripts/verify-int10c-retrieval-execution.py")
    )
    baseline = benchmark_baseline(service, graph)
    rid = sorted(graph[4])[0]
    events = service.graph.events
    find_events = service.graph.find_events

    def alert_projection(page):
        rows = []
        for row in page["items"]:
            props = row["props"]
            if props["record_id"] == rid:
                # Substitute a finding at the already-verified graph reader boundary.
                props = props | {
                    "class_uid": 2004,
                    "mapping_id": "suricata.alert",
                    "src_ip": "192.0.2.1",
                    "src_port": 443,
                    "observations_json": json.dumps(
                        [
                            {
                                "role": "EVIDENCE_OCCURRENCE",
                                "field_path": f"/evidences/{i}",
                            }
                            for i in range(occurrences)
                        ]
                    ),
                }
            rows.append(row | {"props": props})
        return page | {"items": rows}

    monkeypatch.setattr(
        service.graph, "events", lambda **kwargs: alert_projection(events(**kwargs))
    )
    monkeypatch.setattr(
        service.graph,
        "find_events",
        lambda *args, **kwargs: alert_projection(find_events(*args, **kwargs)),
    )
    public = service.retrieve(FindEvents())
    alert = next(
        row["props"]
        for row in public.data["events"]
        if row["props"]["record_id"] == rid
    )
    assert alert["class_uid"] == 2004 and "observations_json" not in alert
    view = verify["Benchmark"](service, baseline).views[rid]
    assert view.kind == "alert"
    assert view.payload["evidences"] == (
        [{"src_endpoint": {"ip": "192.0.2.1", "port": 443}}]
        if occurrences == 1
        else [{}, {}]
    )
