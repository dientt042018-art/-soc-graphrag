import json

import pytest
from pydantic import ValidationError
from test_int10a_query_understanding import (
    literal,
    objective,
    ready,
    reference,
    request,
    run,
)

from soc_graphrag.modules.graph_retrieval import RetrievalPlanner
from soc_graphrag.modules.graphrag.output_diagnostics import _SafeValues, _view
from soc_graphrag.modules.graphrag.prompts import output_schema
from soc_graphrag.modules.graphrag.query_models import (
    Interpretation,
    Objective,
    Output,
    State,
)


def aggregate(kind=None, *, operation="COUNT", target="EVENT", **selection):
    return objective(fields={"source_event_type": kind}, expected="AGGREGATION") | {
        "aggregation": {"operation": operation, "target": target, **selection}
    }


def entity(target="ENTITY_VALUE", entity_type="IPAddress", role="SOURCE_IP"):
    return {"target": target, "entity_type": entity_type, "relationship_role": role}


def property_filter(event_type, field, operator, value):
    return {
        "source_event_type": event_type,
        "property_filters": [{"property": field, "operator": operator, "value": value}],
    }


@pytest.mark.parametrize(
    ("question", "draft"),
    [
        ("How many security alerts?", aggregate("alert")),
        (
            "How many distinct source IPs?",
            aggregate(operation="COUNT_DISTINCT", **entity()),
        ),
        (
            "How many distinct source IP entities?",
            aggregate(operation="COUNT_DISTINCT", **entity("ENTITY_ID")),
        ),
        (
            "How many high severity alerts?",
            aggregate("alert")
            | {"constraints": property_filter("alert", "severity_id", ">=", 4)},
        ),
        (
            "Any DNS queries for example.com?",
            objective(
                expected="EXISTS",
                fields={"source_event_type": "dns"},
                subjects=(
                    literal("example.com", "DOMAIN")
                    | {"relationship_role": "QUERIES_DOMAIN"},
                ),
            ),
        ),
        (
            "Any HTTP 404 requests?",
            objective(
                expected="EXISTS",
                fields=property_filter("http_request", "response_code", "=", 404),
            ),
        ),
        (
            "Any connection from 192.0.2.1 to 192.0.2.2?",
            objective(
                expected="EXISTS",
                fields={"source_event_type": "flow"},
                subjects=(
                    literal("192.0.2.1", "IP") | {"relationship_role": "SOURCE_IP"},
                    literal("192.0.2.2", "IP")
                    | {"relationship_role": "DESTINATION_IP"},
                ),
            ),
        ),
        (
            "How many bytes in all flows?",
            aggregate(
                "flow", operation="SUM", target="EVENT_PROPERTY", property="total_bytes"
            ),
        ),
        (
            "What is the average flow size?",
            aggregate(
                "flow", operation="AVG", target="EVENT_PROPERTY", property="total_bytes"
            ),
        ),
        (
            "List the top five source IPs by event count.",
            aggregate(group_by=entity(), order="VALUE_DESC", limit=5),
        ),
        (
            "Count alerts by severity.",
            aggregate(
                "alert",
                group_by={"target": "EVENT_PROPERTY", "property": "severity_id"},
            ),
        ),
        (
            "Count events by account.",
            aggregate(group_by=entity(entity_type="Account", role="HAS_ACCOUNT")),
        ),
    ],
)
def test_objective_representation(question, draft):
    data = ready(draft)
    parsed = Interpretation.model_validate_json(json.dumps(data), strict=True)
    assert (
        Interpretation.model_validate_json(parsed.model_dump_json(), strict=True)
        == parsed
    )
    verdict = run(data, request(question))
    assert verdict.status is State.READY
    assert verdict.objectives == parsed.objectives


@pytest.mark.parametrize(
    "draft",
    [
        objective(expected="AGGREGATION"),
        objective(expected="EVENTS")
        | {"aggregation": {"target": "EVENT", "operation": "COUNT"}},
        aggregate(operation="SUM", target="EVENT_PROPERTY", property="http_method"),
        aggregate(operation="AVG", **entity()),
        aggregate(operation="COUNT_DISTINCT", **entity(entity_type="Domain")),
        aggregate(group_by={"target": "EVENT"}),
        aggregate(order="VALUE_DESC", limit=5),
        objective(fields=property_filter("alert", "severity_id", "=", "4")),
        objective(fields=property_filter("flow", "dst_port", "=", 65536)),
        objective(fields=property_filter("http_request", "http_method", ">", "GET")),
        objective(fields=property_filter("alert", "severity_id", "IN", 4)),
        objective(fields=property_filter("alert", "unprojected", "=", 4)),
        objective(
            subjects=(
                literal("example.com", "DOMAIN") | {"relationship_role": "SOURCE_IP"},
            )
        ),
    ],
)
def test_invalid_schema_values(draft):
    with pytest.raises(ValidationError):
        Objective.model_validate_json(json.dumps(draft), strict=True)


def test_provider_schema_and_legacy_round_trip():
    defs = output_schema()["$defs"]
    assert set(defs["Output"]["enum"]) == {o.value for o in Output} and len(Output) == 7
    assert defs["Aggregation"]["required"] == ["target", "operation"]
    assert "group_by" not in defs["Constraints"]["properties"]
    assert "entity_filters" not in defs["Objective"]["properties"]
    old = run(
        ready(
            objective(
                expected="GROUPED_COUNTS", fields={"group_by": "source_event_type"}
            )
        )
    )
    assert old.status is State.READY
    assert old.objectives[0].expected_output is Output.AGGREGATION
    assert (
        RetrievalPlanner().plan(old).plan.steps[0].parameters.group_by
        == "source_event_type"
    )


@pytest.mark.parametrize(
    ("rule", "kind"),
    [
        ("EC.01", "alert"),
        ("EC.02", "dns"),
        ("EC.03-O", "ssh_login_accepted"),
    ],
)
def test_correlation_and_dependency_remain_representable(rule, kind):
    result = run(
        ready(
            objective("seed", fields={"source_event_type": kind}),
            objective(
                "related",
                expected="CORRELATIONS",
                fields={"correlation_rule": rule},
                subjects=(reference("seed"),),
            ),
        )
    )
    assert result.status is State.READY
    assert result.execution_order == ("seed", "related")


def test_bound_subject_role_is_checked_against_parent_entity_type():
    seed = objective("seed", expected="ENTITIES", fields={"entity_type": "IPAddress"})
    related = objective(
        "related", subjects=(reference("seed") | {"relationship_role": "SOURCE_IP"},)
    )
    valid = run(ready(seed, related))
    assert valid.status is State.READY
    plan = RetrievalPlanner().plan(valid).plan
    assert plan.steps[1].parameters.role == "SOURCE_IP"
    assert plan.steps[1].dependencies == ("seed",)
    seed["constraints"]["entity_type"] = "Domain"
    assert run(ready(seed, related)).reason == "RELATIONSHIP_ENTITY_TYPE_MISMATCH"


def test_diagnostics_mask_property_operands():
    draft = aggregate("http_request") | {
        "constraints": property_filter(
            "http_request", "http_method", "=", "private-value"
        )
    }
    parsed = Objective.model_validate_json(json.dumps(draft), strict=True)
    detail = _view((parsed,), "A", _SafeValues(None))[0]
    assert detail["aggregation"] == {
        "target": "EVENT",
        "operation": "COUNT",
        "order": "KEY_ASC",
    }
    assert detail["constraints"]["property_filters"] == [
        {"property": "http_method", "operator": "=", "value": "REDACTED_1"}
    ]
