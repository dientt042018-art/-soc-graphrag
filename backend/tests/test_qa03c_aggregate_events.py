"""Aggregate semantics with known Event/relationship data and a graph double."""

from types import SimpleNamespace

import pytest

from soc_graphrag.modules.graphrag.graph_retrieval.graph import (
    EventEntityFilter,
    EventFilter,
    EventPropertyFilter,
    GraphQueryLimit,
    GraphQueryService,
)

SOURCE = "a3bdaa52-b269-4c85-9713-474753778881"


@pytest.fixture
def graph(monkeypatch):
    reader = object.__new__(GraphQueryService)
    reader.environment_id = "00000000-0000-4000-8000-000000000001"
    rows = [
        {
            "props": {
                "record_id": str(i),
                "source_event_type": kind,
                "severity_id": severity,
                "source_id": SOURCE if i < 2 else "other",
                "sensor_scope": scope,
            }
        }
        for i, (kind, severity, scope) in enumerate(
            [
                ("alert", 4, "sensor:a"),
                ("alert", 2, "sensor:a"),
                ("flow", None, "sensor:b"),
            ]
        )
    ]
    entities = {
        "ip-a": ("192.0.2.1", "sensor:a"),
        "ip-b": ("192.0.2.1", "sensor:b"),
        "ip-c": ("192.0.2.2", "sensor:a"),
        "ip-d": ("192.0.2.3", "sensor:a"),
        "acct": ("analyst", "account:a"),
    }
    edges = [
        [
            ("SOURCE_IP", "ip-a"),
            ("SOURCE_IP", "ip-a"),
            ("SOURCE_IP", "ip-d"),
            ("DESTINATION_IP", "ip-c"),
            ("HAS_ACCOUNT", "acct"),
        ],
        [("SOURCE_IP", "ip-a"), ("DESTINATION_IP", "ip-c")],
        [("SOURCE_IP", "ip-b")],
    ]

    def verified(row):
        links = edges[int(row["props"]["record_id"])]
        return SimpleNamespace(
            entities=[
                {
                    "props": {
                        "entity_id": eid,
                        "identity_value": entities[eid][0],
                        "entity_type": "Account" if eid == "acct" else "IPAddress",
                        "identity_scope": entities[eid][1],
                        "environment_id": reader.environment_id,
                    }
                }
                for _, eid in links
            ],
            relationships=[{"entity_id": eid, "type": role} for role, eid in links],
        )

    def query(_, cypher, *, skip, take, **params):
        selected = rows
        assert take <= 250
        assert "e.environment_id=$env" in cypher
        if params["source_ids"]:
            selected = [
                r for r in selected if r["props"]["source_id"] in params["source_ids"]
            ]
        if params["scopes"]:
            selected = [
                r for r in selected if r["props"]["sensor_scope"] in params["scopes"]
            ]
        if "property_0" in params:
            assert "e[$property_0] >= $value_0" in cypher
            selected = [
                r
                for r in selected
                if (r["props"][params["property_0"]] or 0) >= params["value_0"]
            ]
        if "entity_type_0" in params:
            assert "AND EXISTS { MATCH (e)-[link]->(n:Entity)" in cypher
            selected = [
                r
                for r in selected
                if any(
                    role == params["entity_role_0"]
                    and entities[eid][0] == params["entity_value_0"]
                    for role, eid in edges[int(r["props"]["record_id"])]
                )
            ]
        return selected[skip : skip + take]

    monkeypatch.setattr(reader, "_read", lambda fn: fn(None))
    monkeypatch.setattr(reader, "_rows", query)
    monkeypatch.setattr(reader, "_check_scope", lambda _: None)
    monkeypatch.setattr(reader, "_event", lambda row: row)
    monkeypatch.setattr(reader, "_verified_record", verified)
    return reader, rows


@pytest.mark.parametrize(
    ("operation", "value"),
    [
        ("COUNT", 2),
        ("COUNT_DISTINCT", 2),
        ("SUM", 6),
        ("AVG", 3),
        ("MIN", 2),
        ("MAX", 4),
    ],
)
def test_numeric_operations(graph, operation, value):
    reader, _ = graph
    result = reader.aggregate_events(operation=operation, field="severity_id")
    assert result["count"] == 3
    assert result["metric_value"] == value


@pytest.mark.parametrize(
    ("role", "field", "value"),
    [
        ("SOURCE_IP", "entity_id", 3),
        ("SOURCE_IP", "entity_value", 2),
        ("DESTINATION_IP", "entity_value", 1),
    ],
)
def test_distinct_entity(graph, role, field, value):
    reader, _ = graph
    result = reader.aggregate_events(
        operation="COUNT_DISTINCT", field=field, metric_role=role
    )
    assert result["metric_value"] == value


def test_groups(graph):
    reader, rows = graph
    rows[0]["props"]["account_observation_scope"] = "account:a"
    assert reader.aggregate_events()["count"] == 3
    assert reader.aggregate_events(group_by="source_event_type")["groups"] == [
        {"value": "alert", "count": 2},
        {"value": "flow", "count": 1},
    ]
    assert reader.aggregate_events(group_by="entity_value", group_role="SOURCE_IP")[
        "groups"
    ] == [
        {"value": "192.0.2.1", "count": 3, "metric_value": 3},
        {"value": "192.0.2.3", "count": 1, "metric_value": 1},
    ]
    assert reader.aggregate_events(group_by="entity_value", group_role="HAS_ACCOUNT")[
        "groups"
    ] == [
        {"value": "analyst", "count": 1, "metric_value": 1},
    ]
    result = reader.aggregate_events(
        group_by="severity_id",
        operation="SUM",
        field="severity_id",
        group_order="VALUE_DESC",
        group_limit=1,
    )
    assert result["groups"] == [{"value": 4, "count": 1, "metric_value": 4}]
    assert result["groups_truncated"] is True
    assert (result["group_count"], result["metric_value"], result["complete"]) == (
        3,
        6,
        True,
    )
    assert (
        reader.aggregate_events(operation="SUM", field="dst_port")["metric_value"]
        is None
    )


def test_extended_filter_and_scope(graph):
    reader, _ = graph
    filters = EventFilter(
        source_ids=(SOURCE,),
        scopes=("sensor:a",),
        property_filters=(EventPropertyFilter("severity_id", ">=", 3),),
        entity_filters=(EventEntityFilter("IPAddress", "192.0.2.1", "SOURCE_IP"),),
    )
    assert reader.aggregate_events(filters=filters)["count"] == 1
    assert (
        reader.aggregate_events(
            filters=filters,
            field="entity_value",
            metric_role="HAS_ACCOUNT",
            operation="COUNT_DISTINCT",
        )["metric_value"]
        == 0
    )


def test_batches_and_failure(graph, monkeypatch):
    reader, rows = graph
    rows[:] = [{"props": {"record_id": str(i)}} for i in range(1001)]
    assert reader.aggregate_events(max_events=1001)["count"] == 1001
    with pytest.raises(GraphQueryLimit, match="EVENT_BUDGET"):
        reader.aggregate_events()

    def verify(row):
        if row["props"]["record_id"] == "1000":
            raise ValueError("no matching runtime ACK")

    monkeypatch.setattr(reader, "_event", verify)
    with pytest.raises(ValueError, match="ACK"):
        reader.aggregate_events(max_events=1001)


@pytest.mark.parametrize(
    "options",
    [
        {"operation": "SUM", "field": "http_method"},
        {"operation": "COUNT_DISTINCT", "field": "entity_id"},
        {"group_by": "entity_value", "group_role": "NOT_A_ROLE"},
        {"group_by": "e.class_uid"},
        {"group_limit": 3},
    ],
)
def test_reject_invalid(graph, options):
    reader, _ = graph
    with pytest.raises(ValueError):
        reader.aggregate_events(**options)
