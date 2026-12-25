import json
from types import SimpleNamespace
from uuid import uuid4

import pytest
from test_int10a_query_understanding import (
    FakeClient,
    literal,
    objective,
    ready,
    request,
)

from soc_graphrag.modules.graph_retrieval import RetrievalPlanner
from soc_graphrag.modules.graphrag.query_models import (
    Capability,
    Mode,
    QueryResult,
    State,
    TimeWindow,
)
from soc_graphrag.modules.graphrag.query_understanding import QueryUnderstandingService
from soc_graphrag.modules.investigation import InvestigationOrchestrator


def clarification(reason):
    return {
        "status": "NEEDS_CLARIFICATION",
        "reason": reason,
        "objectives": [],
    }


def investigation(question, *, scoped=True, with_source=False, **override):
    req = request(question, mode=Mode.INVESTIGATION)
    scope = f"ds02:{req.context.environment_id}:{'a' * 64}:sensor:fixture"
    source = uuid4()
    context = req.context.model_copy(
        update=(
            {
                "selected_scope": scope if scoped else None,
                "allowed_scopes": (scope,) if scoped else (),
                "allow_all_sources": not with_source,
                "allowed_source_ids": (source,) if with_source else (),
                "selected_source_id": source if with_source else None,
            }
            | override
        )
    )
    return req.model_copy(update={"context": context})


def recover_at_investigation_boundary(query: QueryResult, req):
    evidence = SimpleNamespace(
        context={
            "target_id": str(req.context.graph_target_id),
            "environment_id": str(req.context.environment_id),
        }
    )
    orchestrator = InvestigationOrchestrator(lambda _: query, evidence)
    return orchestrator._recover_seed(query, req)


@pytest.mark.parametrize(
    ("reason", "question", "ip", "with_source"),
    [
        (
            "SCOPE_REQUIRED",
            "Điều tra dấu hiệu dò quét của IP 172.19.131.174.",
            "172.19.131.174",
            False,
        ),
        (
            "AMBIGUOUS_REQUEST",
            "Điều tra dấu hiệu dò quét của IP 172.19.131.174.",
            "172.19.131.174",
            True,
        ),
        (
            "AMBIGUOUS_REQUEST",
            "Hãy rà soát hoạt động dò quét từ IP 192.0.2.81.",
            "192.0.2.81",
            False,
        ),
        (
            "SCOPE_REQUIRED",
            "Kiểm tra IP 198.51.100.24 có dấu hiệu dò quét không?",
            "198.51.100.24",
            False,
        ),
        (
            "AMBIGUOUS_REQUEST",
            "Investigate scanning activity for IP 2001:DB8::20.",
            "2001:DB8::20",
            False,
        ),
    ],
)
def test_grounded_investigation_survives_spurious_provider_clarification(
    reason, question, ip, with_source
):
    req = investigation(question, with_source=with_source)
    req = req.model_copy(update={"time": TimeWindow(start_ms=1000, end_ms=2000)})
    client = FakeClient(clarification(reason))
    drafts = []
    understood = QueryUnderstandingService(client).understand(
        req, on_interpretation=drafts.append
    )
    assert understood.status is State.NEEDS_CLARIFICATION
    result = recover_at_investigation_boundary(understood, req)
    assert (
        result.status is State.READY
        and result.reason is None
        and result.clarification is None
    )
    assert len(client.calls) == 1 and len(result.attempts) == 1
    assert drafts[0].reason == reason
    (seed,) = result.objectives
    assert (
        seed.subjects[0].value == ip and seed.constraints.source_event_type == "alert"
    )
    assert seed.constraints.scope == req.context.selected_scope
    assert seed.constraints.source_id == req.context.selected_source_id
    assert (seed.constraints.start_ms, seed.constraints.end_ms) == (1000, 2000)
    plan = RetrievalPlanner().plan(result)
    assert (
        plan.status == "READY"
        and plan.plan.steps[0].parameters.filters.scope == req.context.selected_scope
    )


@pytest.mark.parametrize(
    ("question", "scoped", "reason"),
    [
        ("Điều tra dấu hiệu dò quét.", True, "AMBIGUOUS_REQUEST"),
        (
            "Điều tra dấu hiệu dò quét của IP 192.0.2.10 hoặc 192.0.2.11.",
            True,
            "AMBIGUOUS_REQUEST",
        ),
        ("Điều tra dấu hiệu dò quét của IP 192.0.2.10 hôm qua.", True, "TIME_REQUIRED"),
        (
            "Điều tra dấu hiệu dò quét của IP 192.0.2.10 hôm qua.",
            True,
            "AMBIGUOUS_REQUEST",
        ),
        (
            "Điều tra dấu hiệu dò quét của IP 192.0.2.10 chỉ trên cổng 22.",
            True,
            "AMBIGUOUS_REQUEST",
        ),
        (
            "Không điều tra dấu hiệu dò quét của IP 192.0.2.10.",
            True,
            "AMBIGUOUS_REQUEST",
        ),
        ("Kiểm tra tương quan của sự kiện này.", True, "SEED_REQUIRED"),
    ],
)
def test_real_missing_or_extra_context_is_not_erased(question, scoped, reason):
    fake = FakeClient(clarification(reason))
    result = QueryUnderstandingService(fake).understand(
        investigation(question, scoped=scoped)
    )
    assert result.status is State.NEEDS_CLARIFICATION and result.reason == reason
    assert not result.objectives and len(fake.calls) == 1


def test_scope_injected_for_valid_provider_objective_and_hidden_from_prompt():
    req = investigation(
        "Điều tra dấu hiệu dò quét của IP 192.0.2.10.", with_source=True
    )
    fake = FakeClient(ready(objective(subjects=[literal("192.0.2.10", "IP")])))
    result = QueryUnderstandingService(fake).understand(req)
    system, payload, _ = fake.calls[0]
    assert (
        result.status is State.READY
        and result.objectives[0].constraints.scope == req.context.selected_scope
    )
    assert "supplied mode, permissions and selection as authoritative" in system
    assert json.loads(payload)["selection"]["has_scope"] is True
    assert (
        req.context.selected_scope not in payload
        and str(req.context.selected_source_id) not in payload
    )


def test_recovered_objective_does_not_bypass_capability():
    req = investigation(
        "Điều tra dấu hiệu dò quét của IP 192.0.2.10.",
        capabilities=frozenset({Capability.FIND_ENTITIES}),
    )
    understood = QueryUnderstandingService(
        FakeClient(clarification("AMBIGUOUS_REQUEST"))
    ).understand(req)
    result = recover_at_investigation_boundary(understood, req)
    assert result.status is State.READY
    assert RetrievalPlanner().plan(result).reason == "REQUIRED_OPERATION_NOT_AUTHORIZED"


def test_grounded_topic_does_not_recover_out_of_scope_ready_draft():
    req = investigation("Điều tra dấu hiệu dò quét của IP 192.0.2.10.")
    draft = ready(
        objective(fields={"scope": "foreign"}, subjects=[literal("192.0.2.10", "IP")]),
    )
    result = QueryUnderstandingService(FakeClient(draft)).understand(req)
    assert result.reason == "SCOPE_OUTSIDE_CONTEXT" and not result.objectives


def test_seed_uses_the_catalog_task_for_a_different_investigation_goal():
    req = investigation(
        "Kiểm tra dấu hiệu thăm dò đường dẫn của IP 192.0.2.10.",
        scoped=False,
        with_source=True,
    )
    understood = QueryUnderstandingService(
        FakeClient(clarification("AMBIGUOUS_REQUEST"))
    ).understand(req)
    result = recover_at_investigation_boundary(understood, req)
    assert result.status is State.READY
    (seed,) = result.objectives
    assert seed.constraints.source_event_type == "http_request"
    assert seed.constraints.source_id == req.context.selected_source_id
    assert seed.constraints.scope is None


def test_scope_for_another_environment_does_not_trigger_recovery():
    foreign = f"ds02:{uuid4()}:{'a' * 64}:sensor:fixture"
    req = investigation(
        "Điều tra dấu hiệu dò quét của IP 192.0.2.10.",
        allowed_scopes=(foreign,),
        selected_scope=foreign,
    )
    understood = QueryUnderstandingService(
        FakeClient(clarification("SCOPE_REQUIRED"))
    ).understand(req)
    result = recover_at_investigation_boundary(understood, req)
    assert result.status is State.NEEDS_CLARIFICATION and not result.objectives
