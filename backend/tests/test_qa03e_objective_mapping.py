from dataclasses import replace
from types import SimpleNamespace
from uuid import uuid4

import pytest
from test_int10a_query_understanding import (
    literal,
    objective,
    ready,
    reference,
    request,
    run,
)
from test_qa03c_aggregate_events import graph as graph
from test_qa03d_objective_schema import aggregate, entity, property_filter

from soc_graphrag.core.config import PROJECT_ROOT
from soc_graphrag.modules.graph_retrieval import (
    RetrievalExecutor,
    RetrievalPlan,
    RetrievalPlanner,
)
from soc_graphrag.modules.graph_retrieval.executor import _request
from soc_graphrag.modules.graph_retrieval.graph import (
    EventEntityFilter,
    EventPropertyFilter,
    GraphQueryService,
)
from soc_graphrag.modules.graph_retrieval.retrieval import EvidenceRetrievalService
from soc_graphrag.modules.graphrag.business_evaluation import OracleClient, load_corpus
from soc_graphrag.modules.graphrag.query_models import TimeWindow
from soc_graphrag.modules.graphrag.query_understanding import QueryUnderstandingService


def service(reader, context):
    reader.environment_id = str(context.environment_id)
    reader.target_id = str(context.graph_target_id)
    reader.target = SimpleNamespace(database_id="fixture")
    reader.service = SimpleNamespace(
        artifacts=SimpleNamespace(reference=SimpleNamespace(sha256="a" * 64))
    )
    return EvidenceRetrievalService(reader)


def test_combined_filter_maps_each_role_and_legacy_observation():
    source = uuid4()
    req = request(
        "Find flow from 192.0.2.1 to 192.0.2.2 for analyst.", selected_source_id=source
    )
    scope = f"ds02:{req.context.environment_id}:{'a' * 64}:sensor:lab"
    req = req.model_copy(
        update={
            "context": req.context.model_copy(
                update={
                    "allowed_scopes": (scope,),
                    "selected_scope": scope,
                }
            )
        }
    )
    req = req.model_copy(update={"time": TimeWindow(start_ms=10, end_ms=20)})
    draft = objective(
        expected="EXISTS",
        fields=property_filter("flow", "dst_port", ">=", 443),
        subjects=(
            literal("192.0.2.1", "IP") | {"relationship_role": "SOURCE_IP"},
            literal("192.0.2.2", "IP") | {"relationship_role": "DESTINATION_IP"},
            literal("analyst", "USERNAME"),
        ),
    )
    query = run(ready(draft), req)
    plan = RetrievalPlanner().plan(query).plan
    tool = _request(plan.steps[0], query.request.context, None, None)
    assert tool.filters.entity_filters == (
        EventEntityFilter("IPAddress", "192.0.2.1", "SOURCE_IP"),
        EventEntityFilter("IPAddress", "192.0.2.2", "DESTINATION_IP"),
    )
    assert tool.filters.property_filters == (
        EventPropertyFilter("dst_port", ">=", 443),
    )
    assert (
        tool.filters.observed_account == "analyst" and tool.filters.observed_ip is None
    )
    assert (tool.filters.start_ms, tool.filters.end_ms) == (10, 20)
    assert (tool.filters.source_id, tool.filters.source_event_type) == (
        str(source),
        "flow",
    )
    assert tool.filters.scope == scope
    assert RetrievalPlan.model_validate_json(plan.model_dump_json()) == plan


@pytest.mark.parametrize(
    ("operation", "metric"),
    [
        ("COUNT", 2),
        ("COUNT_DISTINCT", 2),
        ("SUM", 6),
        ("AVG", 3),
        ("MIN", 2),
        ("MAX", 4),
    ],
)
def test_operations_reach_verified_aggregate_contract(graph, operation, metric):
    reader, _ = graph
    draft = aggregate(
        operation=operation, target="EVENT_PROPERTY", property="severity_id"
    )
    query = run(ready(draft), request())
    plan = RetrievalPlanner().plan(query).plan
    backend = service(reader, query.request.context)
    executed = RetrievalExecutor(backend).execute(plan, query)
    assert executed.status == "COMPLETE", executed.diagnostics
    assert executed.objectives[0].exact_count == 3
    (result,) = executed.evidence_set.aggregations.values()
    assert (result["count"], result["operation"], result["metric_value"]) == (
        3,
        operation,
        metric,
    )


def test_entity_ids_values_group_order_and_limit(graph):
    reader, _ = graph
    for target, expected in (("ENTITY_ID", 3), ("ENTITY_VALUE", 2)):
        draft = aggregate(
            operation="COUNT_DISTINCT",
            **entity(target),
            group_by=entity(),
            order="VALUE_DESC",
            limit=1,
        )
        query = run(ready(draft), request())
        plan = RetrievalPlanner().plan(query).plan
        backend = service(reader, query.request.context)
        step = plan.steps[0]
        tool = _request(step, query.request.context, None, None)
        assert tool.field == target.lower() and tool.group_by == "entity_value"
        assert tool.metric_entity_type == tool.group_entity_type == "IPAddress"
        assert tool.metric_role == tool.group_role == "SOURCE_IP"
        executed = RetrievalExecutor(backend).execute(plan, query)
        assert executed.status == "COMPLETE", executed.diagnostics
        (payload,) = executed.evidence_set.aggregations.values()
        assert payload["count"] == 3 and payload["metric_value"] == expected
        assert payload["group_count"] == 2 and payload["groups_truncated"]
        assert payload["groups"] == [
            {
                "value": "192.0.2.1",
                "count": 3,
                "metric_value": 2 if target == "ENTITY_ID" else 1,
            }
        ]


def test_retrieval_rejects_inconsistent_extended_aggregate_metadata(graph, monkeypatch):
    reader, _ = graph
    query = run(ready(aggregate(group_by=entity(), limit=1)), request())
    plan = RetrievalPlanner().plan(query).plan
    backend = service(reader, query.request.context)
    retrieve = backend.retrieve

    def corrupted(tool):
        bundle = retrieve(tool)
        aggregate = bundle.data["aggregate"] | {"groups_truncated": False}
        return replace(bundle, data=bundle.data | {"aggregate": aggregate})

    monkeypatch.setattr(backend, "retrieve", corrupted)
    result = RetrievalExecutor(backend).execute(plan, query)
    assert result.status == "FAILED"
    assert "INVALID_AGGREGATE_GROUP_LIMIT" in result.steps[0].diagnostics
    assert not result.evidence_set.aggregations


def test_bound_entity_scope_pin_does_not_replace_authorized_filter_scope():
    req = request("Find accounts and events on host-a.")
    prefix = f"ds02:{req.context.environment_id}:{'a' * 64}:"
    account_scope = prefix + "host-account-label:host-a"
    host_scope = prefix + "host:host-a"
    req = req.model_copy(
        update={
            "context": req.context.model_copy(
                update={
                    "allowed_scopes": (account_scope, host_scope),
                }
            )
        }
    )
    query = run(
        ready(
            objective(
                "account", expected="ENTITIES", fields={"entity_type": "Account"}
            ),
            objective(
                "event",
                subjects=(
                    reference("account") | {"relationship_role": "HAS_ACCOUNT"},
                    literal("host-a", "HOSTNAME")
                    | {"relationship_role": "OBSERVED_ON"},
                ),
            ),
        ),
        req,
    )
    plan = RetrievalPlanner().plan(query).plan
    seed = {
        "entity_id": "a" * 64,
        "identity_scope": account_scope,
        "environment_id": str(req.context.environment_id),
    }
    tool = _request(plan.steps[1], req.context, seed, None)
    assert tool.seed_scope == account_scope and tool.role == "HAS_ACCOUNT"
    assert tool.filters.scopes == (account_scope, host_scope)
    assert tool.filters.entity_filters == (
        EventEntityFilter("Device", "host-a", "OBSERVED_ON"),
    )


def test_all_approved_oracles_run_through_planning_and_empty_graph(monkeypatch):
    corpus = load_corpus(
        PROJECT_ROOT / "resources/query_understanding/soc_business_evaluation_v2.json"
    )
    reader = object.__new__(GraphQueryService)
    monkeypatch.setattr(reader, "_read", lambda fn: fn(None))
    monkeypatch.setattr(reader, "_rows", lambda *_args, **_params: [])
    monkeypatch.setattr(reader, "_check_scope", lambda _: None)
    checked = []
    for case in corpus.cases:
        query = QueryUnderstandingService(
            OracleClient(case.oracle.model_dump_json())
        ).understand(case.request)
        planned = RetrievalPlanner().plan(query)
        if case.oracle.status == "READY":
            assert planned.status == "READY", (case.case_id, planned.reason)
            execution = RetrievalExecutor(
                service(reader, query.request.context)
            ).execute(planned.plan, query)
            assert execution.status == "COMPLETE", (case.case_id, execution)
            assert execution.budget.tool_calls > 0
        else:
            assert planned.status == "BLOCKED" and planned.reason == case.oracle.reason
        checked.append(case.case_id)
    assert len(set(checked)) == 50
