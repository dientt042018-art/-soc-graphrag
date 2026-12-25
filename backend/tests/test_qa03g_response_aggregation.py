import json

import pytest
from test_int10a_query_understanding import ready, request, run
from test_int10f_graphrag_integration import Mock
from test_qa03c_aggregate_events import graph as graph
from test_qa03d_objective_schema import aggregate, entity
from test_qa03e_objective_mapping import service

from soc_graphrag.infrastructure.llm import ErrorCode, LLMError
from soc_graphrag.modules.graph_retrieval import RetrievalExecutor, RetrievalPlanner
from soc_graphrag.modules.investigation.models import RetrievalStage
from soc_graphrag.modules.response_generation.service import (
    MAX_GROUPS,
    ResponseService,
    describe_aggregate,
)


def generate(graph, draft, reply, *, partial=False):
    reader, _ = graph
    query = run(ready(draft), request())
    plan = RetrievalPlanner().plan(query).plan
    execution = RetrievalExecutor(service(reader, query.request.context)).execute(
        plan, query
    )
    assert execution.status == "COMPLETE"
    if partial:
        objective = execution.objectives[0].model_copy(update={"status": "PARTIAL"})
        execution = execution.model_copy(update={"objectives": (objective,)})
    mock = Mock(reply)
    response = ResponseService(mock, provider="mock", model="fixture").generate(
        query,
        (RetrievalStage(number=1, plan=plan, execution=execution),),
        "PARTIAL" if partial else "COMPLETE",
    )
    return response, mock


@pytest.mark.parametrize(
    ("operation", "metric", "word"),
    [
        ("COUNT", 2, "số đếm"),
        ("COUNT_DISTINCT", 2, "số giá trị phân biệt"),
        ("SUM", 6, "tổng"),
        ("AVG", 3.0, "trung bình"),
        ("MIN", 2, "nhỏ nhất"),
        ("MAX", 4, "lớn nhất"),
    ],
)
def test_context_and_fallback_keep_verified_metric_separate(
    graph, operation, metric, word
):
    draft = aggregate(
        operation=operation, target="EVENT_PROPERTY", property="severity_id"
    )
    response, mock = generate(graph, draft, LLMError(ErrorCode.API_FAILURE))
    _, text, schema = mock.calls[0]
    payload = json.loads(text)
    assert set(schema["properties"]) == {"answer"}
    agg = payload["results"][0]["aggregation"]
    assert agg == {
        "complete": True,
        "operation": operation,
        "target": "EVENT_PROPERTY",
        "count": 3,
        "metric_value": metric,
        "group_count": 0,
        "groups": [],
        "groups_truncated": False,
        "field": "severity_id",
    }
    assert payload["evidence"]["E1"] | agg == payload["evidence"]["E1"]
    assert response.status == "FALLBACK" and response.coverage[0].exact_count == 3
    assert "tổng số sự kiện: 3" in response.answer
    assert f"{word}: {metric:g}" in response.answer
    assert "metric_value" not in response.answer
    assert [citation.code for citation in response.citations] == ["E1"]
    assert response.citations[0].reference.kind == "aggregations"
    assert "aggregation" not in response.model_dump()


def test_group_metrics_truncated_without_changing_group_or_event_totals(graph):
    draft = aggregate(
        operation="COUNT_DISTINCT",
        **entity("ENTITY_ID"),
        group_by=entity(),
        order="VALUE_DESC",
        limit=1,
    )
    response, mock = generate(graph, draft, LLMError(ErrorCode.API_FAILURE))
    agg = json.loads(mock.calls[0][1])["results"][0]["aggregation"]
    assert agg["target"] == "ENTITY_ID" and agg["metric_role"] == "SOURCE_IP"
    assert agg["count"] == 3 and agg["metric_value"] == 3
    assert agg["group_count"] == 2 and agg["groups_truncated"] is True
    assert agg["groups"] == [{"value": "192.0.2.1", "count": 3, "metric_value": 2}]
    assert "Hiển thị 1/2 nhóm" in response.answer
    assert "192.0.2.1: 3 sự kiện; số định danh thực thể phân biệt: 2" in response.answer
    assert len(response.citations) == 1


def test_legacy_groups_and_local_cap():
    count = MAX_GROUPS + 2
    groups = [{"value": str(i), "count": 1} for i in range(count)]
    view = describe_aggregate(
        {
            "complete": True,
            "count": count,
            "groups": groups,
            "group_by": "source_event_type",
        }
    )
    assert (view["operation"], view["target"], view["metric_value"]) == (
        "COUNT",
        "EVENT",
        count,
    )
    assert view["group_count"] == count and len(view["groups"]) == MAX_GROUPS
    assert view["groups_truncated"] is True and "metric_value" not in groups[0]


def test_missing_numeric_metric_is_not_a_zero_and_partial_is_not_reported(graph):
    draft = aggregate(operation="SUM", target="EVENT_PROPERTY", property="dst_port")
    response, mock = generate(graph, draft, LLMError(ErrorCode.API_FAILURE))
    assert (
        json.loads(mock.calls[0][1])["results"][0]["aggregation"]["metric_value"]
        is None
    )
    assert "; tổng: không có giá trị" in response.answer
    partial, mock = generate(graph, draft, {"answer": "Không dùng."}, partial=True)
    assert not mock.calls and not partial.citations
    assert partial.coverage[0].exact_count is None


def test_legacy_count_answer_and_citation_contract(graph):
    response, mock = generate(
        graph,
        {"objective_id": "a", "expected_output": "COUNT"},
        {"answer": "Có 3 sự kiện [E1]."},
    )
    assert response.status == "GENERATED" and response.answer == "Có 3 sự kiện [E1]."
    assert response.citations[0].code == "E1"
    assert (
        json.loads(mock.calls[0][1])["results"][0]["aggregation"]["metric_value"] == 3
    )
