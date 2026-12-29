"""Exercise FindEvents selection and pagination with a graph query double."""

import re
from operator import eq, ge

import pytest

from soc_graphrag.modules.graphrag.graph_retrieval.graph import (
    EventEntityFilter,
    EventFilter,
    EventPropertyFilter,
    GraphQueryService,
)
from soc_graphrag.modules.graphrag.graph_retrieval.evidence import FindEvents, request_fields


@pytest.fixture
def graph(monkeypatch):
    reader = object.__new__(GraphQueryService)
    source = "a3bdaa52-b269-4c85-9713-474753778881"
    other = "68b085d7-6174-4f1e-926d-024040f301d1"
    ip = ("IPAddress", "192.0.2.1", "sensor:a")
    links = [
        [
            ("SOURCE_IP", *ip),
            ("SOURCE_IP", *ip),
            ("DESTINATION_IP", "IPAddress", "192.0.2.2", "sensor:a"),
        ],
        [
            ("DESTINATION_IP", *ip),
            ("QUERIES_DOMAIN", "Domain", "example.test", "sensor:a"),
            ("DNS_ANSWER_DOMAIN", "Domain", "answer.test", "sensor:a"),
        ],
        [
            ("OBSERVED_ON", "Device", "host-a", "host:a"),
            ("HAS_ACCOUNT", "Account", "analyst", "account:a"),
        ],
        [("SOURCE_IP", "IPAddress", "192.0.2.1", "sensor:b")],
    ]
    properties = [
        dict(source_event_type="alert", severity_id=4, dst_port=443, protocol_num=6),
        dict(source_event_type="dns", protocol_num=17),
        dict(source_event_type="ssh_login_accepted", auth_method="publickey"),
        dict(source_event_type="http_request", response_code=200, http_method="GET"),
    ]
    rows = [
        dict(
            props=dict(
                props,
                record_id=str(i),
                source_id=source if i < 3 else other,
                record_time_ms=100 + i,
            )
        )
        for i, props in enumerate(properties)
    ]
    event_scopes = [{"sensor:a"}, {"sensor:a"}, {"host:a", "account:a"}, {"sensor:b"}]

    def query(_tx, cypher, **p):
        assert "e.environment_id=$env" in cypher
        selected = []
        for i, row in enumerate(rows):
            props = row["props"]
            if any(
                p[k] is not None and props.get(k) != p[k]
                for k in ("source_event_type", "source_id")
            ):
                continue
            if p["source_ids"] and props["source_id"] not in p["source_ids"]:
                continue
            if p["scopes"] and event_scopes[i].isdisjoint(p["scopes"]):
                continue
            if p["start_ms"] is not None and props["record_time_ms"] < p["start_ms"]:
                continue
            checks = re.findall(r"e\[\$property_(\d+)\] (=|>=) \$value_\1", cypher)
            assert len(checks) == sum(k.startswith("property_") for k in p)
            if not all(
                p[f"property_{j}"] in props
                and {"=": eq, ">=": ge}[op](props[p[f"property_{j}"]], p[f"value_{j}"])
                for j, op in checks
            ):
                continue
            if not all(
                any(
                    (kind, value) == (p[f"entity_type_{j}"], p[f"entity_value_{j}"])
                    and p[f"entity_role_{j}"] in (None, role)
                    and (not p["scopes"] or scope in p["scopes"])
                    for role, kind, value, scope in links[i]
                )
                for j in range(cypher.count("EXISTS { MATCH (e)-[link]->(n:Entity)"))
            ):
                continue
            selected.append(row)
        if "entity_type_0" in p:
            assert cypher.count("EXISTS {") == sum(
                k.startswith("entity_type_") for k in p
            )
            assert "n.environment_id=$env" in cypher
            if p["entity_type_0"] == "Account":
                assert "n.identity_scope=e.account_observation_scope" in cypher
            else:
                assert "n.identity_scope IN $scopes" in cypher
        assert cypher.endswith(" SKIP $skip LIMIT $take")
        return selected[p["skip"] : p["skip"] + p["take"]]

    monkeypatch.setattr(reader, "_read", lambda fn: fn(None))
    monkeypatch.setattr(reader, "_rows", query)
    monkeypatch.setattr(reader, "_event", lambda row: row)
    monkeypatch.setattr(reader, "_check_scope", lambda scope: None)
    return reader, source


@pytest.mark.parametrize(
    ("filters", "expected"),
    [
        (
            EventFilter(
                source_event_type="alert",
                property_filters=(EventPropertyFilter("severity_id", ">=", 4),),
            ),
            ["0"],
        ),
        (
            EventFilter(
                entity_filters=(
                    EventEntityFilter("IPAddress", "192.0.2.1", "SOURCE_IP"),
                )
            ),
            ["0", "3"],
        ),
        (
            EventFilter(
                entity_filters=(
                    EventEntityFilter("IPAddress", "192.0.2.1", "DESTINATION_IP"),
                )
            ),
            ["1"],
        ),
        (
            EventFilter(
                entity_filters=(
                    EventEntityFilter("Domain", "example.test", "QUERIES_DOMAIN"),
                )
            ),
            ["1"],
        ),
        (
            EventFilter(
                entity_filters=(
                    EventEntityFilter("Domain", "answer.test", "QUERIES_DOMAIN"),
                )
            ),
            [],
        ),
        (EventFilter(entity_filters=(EventEntityFilter("Device", "host-a"),)), ["2"]),
        (
            EventFilter(
                entity_filters=(
                    EventEntityFilter("Account", "analyst", "HAS_ACCOUNT"),
                ),
                property_filters=(
                    EventPropertyFilter("auth_method", "=", "publickey"),
                ),
            ),
            ["2"],
        ),
        (
            EventFilter(
                source_event_type="alert",
                start_ms=100,
                property_filters=(
                    EventPropertyFilter("dst_port", "=", 443),
                    EventPropertyFilter("protocol_num", "=", 6),
                ),
                entity_filters=(
                    EventEntityFilter("IPAddress", "192.0.2.1", "SOURCE_IP"),
                    EventEntityFilter("IPAddress", "192.0.2.2", "DESTINATION_IP"),
                ),
            ),
            ["0"],
        ),
        (
            EventFilter(
                property_filters=(
                    EventPropertyFilter("response_code", "=", 200),
                    EventPropertyFilter("http_method", "=", "GET"),
                )
            ),
            ["3"],
        ),
    ],
)
def test_selection(graph, filters, expected):
    reader, _ = graph
    page = reader.find_events(filters, limit=20, offset=0)
    assert [row["props"]["record_id"] for row in page["items"]] == expected


def test_paging_and_authority(graph):
    reader, source = graph
    entities = (EventEntityFilter("IPAddress", "192.0.2.1"),)
    filtered = EventFilter(
        entity_filters=entities, source_ids=(source,), scopes=("sensor:a",)
    )
    for offset, expected in enumerate((["0"], ["1"], [])):
        page = reader.find_events(filtered, limit=1, offset=offset)
        assert [row["props"]["record_id"] for row in page["items"]] == expected
    assert request_fields(FindEvents(filtered))["filters"]["entity_filters"] == [
        {"entity_type": "IPAddress", "value": "192.0.2.1", "role": None}
    ]


@pytest.mark.parametrize(
    "filters",
    [
        EventFilter(property_filters=(EventPropertyFilter("e.x", "=", 4),)),
        EventFilter(
            property_filters=(EventPropertyFilter("severity_id", "= 4 OR true", 4),)
        ),
        EventFilter(property_filters=(EventPropertyFilter("dst_port", "=", 65536),)),
        EventFilter(
            property_filters=(EventPropertyFilter("response_code", "=", True),)
        ),
        EventFilter(
            entity_filters=(EventEntityFilter("Domain", "example.test", "SOURCE_IP"),)
        ),
        EventFilter(entity_filters=(EventEntityFilter("Unknown", "example.test"),)),
    ],
)
def test_rejected_before_read(graph, monkeypatch, filters):
    reader, _ = graph
    monkeypatch.setattr(reader, "_read", lambda _: pytest.fail("unexpected graph read"))
    with pytest.raises(ValueError):
        reader.find_events(filters, limit=20, offset=0)
