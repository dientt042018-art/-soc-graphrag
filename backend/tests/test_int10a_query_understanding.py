import json
from collections import Counter
from datetime import UTC, datetime
from uuid import uuid4, uuid5

import httpx
import pytest
from pydantic import SecretStr, ValidationError

from soc_graphrag.core.config import PROJECT_ROOT
from soc_graphrag.core.llm_config import LLMSettings
from soc_graphrag.infrastructure.llm import (
    ErrorCode,
    GeminiClient,
    LLMError,
    StructuredResponse,
    TokenUsage,
)
from soc_graphrag.modules.graphrag.prompts import output_schema
from soc_graphrag.modules.graphrag.query_models import (
    Constraints,
    Mode,
    Objective,
    ObjectiveSubject,
    Output,
    QueryRequest,
    State,
    TimeWindow,
    TrustedContext,
)
from soc_graphrag.modules.graphrag.query_understanding import QueryUnderstandingService
from soc_graphrag.modules.graphrag.validator import validate


class FakeClient:
    def __init__(self, *replies):
        self.replies = iter(replies)
        self.calls = []

    def generate(self, system, text, schema):
        self.calls.append((system, text, schema))
        reply = next(self.replies)
        if isinstance(reply, LLMError):
            raise reply
        return StructuredResponse(
            reply if isinstance(reply, str) else json.dumps(reply), TokenUsage(5, 4, 9)
        )


def request(question="List DNS events.", **kwargs):
    context = TrustedContext(
        environment_id=uuid4(),
        graph_target_id=uuid4(),
        **({"allow_all_sources": True, "mode": Mode.QUERY} | kwargs),
    )
    return QueryRequest(question=question, context=context)


def objective(oid="a", *, fields=None, subjects=(), depends=(), expected="EVENTS"):
    subjects = list(subjects)
    referenced = {
        subject["objective_id"]
        for subject in subjects
        if subject.get("kind") == "OBJECTIVE"
    }
    subjects.extend(reference(dep) for dep in depends if dep not in referenced)
    value = {
        "objective_id": oid,
        "subjects": subjects,
        "expected_output": expected,
    }
    if fields is not None:
        value["constraints"] = fields
    return value


def ready(*objectives):
    return {"status": "READY", "objectives": list(objectives)}


def reference(oid="a"):
    return {"kind": "OBJECTIVE", "objective_id": oid}


def literal(value, value_type):
    return {"kind": "LITERAL", "value": value, "value_type": value_type}


def run(reply, req=None):
    client = FakeClient(reply)
    return QueryUnderstandingService(client).understand(req or request())


def test_simple_single_pass_and_trusted_prompt_boundary():
    req = request("  List DNS events.  ")
    fake = FakeClient(ready(objective(fields={"source_event_type": "dns"})))
    result = QueryUnderstandingService(fake).understand(req)
    assert (
        result.status is State.READY
        and result.request == req
        and result.mode is Mode.QUERY
    )
    assert len(result.objectives) == 1 and result.execution_order == ("a",)
    assert result.attempts[0].total_tokens == 9 and len(fake.calls) == 1
    system, text, schema = fake.calls[0]
    assert "untrusted data" in system and json.loads(text)["question"] == req.question
    assert (
        str(req.context.environment_id) not in text
        and str(req.context.graph_target_id) not in text
    )
    assert (
        len(json.loads(text)["capabilities"]) == 7
        and schema["additionalProperties"] is False
    )
    assert "goal" not in json.dumps(schema)
    assert "depends_on" not in json.dumps(schema)
    assert "result_type" not in json.dumps(schema)
    assert "depends_on" not in schema["$defs"]["Objective"]["properties"]
    assert schema["$defs"]["Constraints"]["properties"]["correlation_rule"][
        "anyOf"
    ][0]["enum"] == ["EC.01", "EC.02", "EC.03-O"]
    assert "intent" not in schema["properties"]


def test_constraints_can_be_omitted_and_normalize_to_empty():
    result = run(
        {
            "status": "READY",
            "objectives": [{"objective_id": "a", "expected_output": "EVENTS"}],
        }
    )
    assert result.status is State.READY
    assert result.objectives[0].constraints == Constraints()


def test_catalog_describes_the_supported_filters_and_aggregation():
    from soc_graphrag.modules.graph_retrieval.graph import (
        _AGGREGATE_NUMERIC_FIELDS,
        _NUMERIC_PROPERTIES,
        _TEXT_PROPERTIES,
    )
    from soc_graphrag.modules.knowledge_graph.schema_v21 import (
        RELATIONSHIP_TARGETS,
        SOURCE_TYPES,
    )

    fake = FakeClient(ready(objective()))
    QueryUnderstandingService(fake).understand(request())
    system, user, schema = fake.calls[0]
    catalog = json.loads(user)["catalog"]
    aggregation = catalog["aggregation"]
    assert set(aggregation["filterable_integer"]) == set(_NUMERIC_PROPERTIES)
    assert set(aggregation["filterable_text"]) == _TEXT_PROPERTIES
    assert set(catalog["event_properties"]) == _AGGREGATE_NUMERIC_FIELDS | _TEXT_PROPERTIES
    assert {k: v["class_uid"] for k, v in catalog["event_types"].items()} == {
        event_type: uid for uid, event_type in SOURCE_TYPES.values()
    }
    assert {k: set(v["to"]) for k, v in catalog["relationship_roles"].items()} == RELATIONSHIP_TARGETS
    assert set(schema["$defs"]["Output"]["enum"]) == {o.value for o in Output}
    assert "AGGREGATION" in system and '"expected_output":"COUNT"' not in system


def test_investigation_dag_and_deferred_reference():
    consumer = objective(
        "correlate",
        expected="CORRELATIONS",
        fields={"correlation_rule": "EC.01"},
        subjects=[reference("seed")],
    )
    result = run(
        ready(
            consumer,
            objective("seed", fields={"source_event_type": "alert"}),
        ),
        request("Investigate alert–Flow matches.", mode=Mode.INVESTIGATION),
    )
    assert result.status is State.READY and result.mode is Mode.INVESTIGATION
    assert result.execution_order == ("seed", "correlate")
    assert result.objectives[0].subjects[0].objective_id == "seed"
    assert result.objectives[0].referenced_objective_ids == ("seed",)


def test_duplicate_typed_reference_is_canonicalized():
    result = run(
        ready(objective(), objective("b", subjects=[reference(), reference()]))
    )
    assert result.status is State.READY
    assert result.execution_order == ("a", "b")
    assert result.objectives[1].referenced_objective_ids == ("a",)
    assert len(result.objectives[1].subjects) == 1


def test_authorized_but_conflicting_dependency_scope_is_invalid():
    req = request(
        "Read evidence from scope-a and scope-b.", allowed_scopes=("scope-a", "scope-b")
    )
    result = run(
        ready(
            objective(fields={"scope": "scope-a"}),
            objective("b", fields={"scope": "scope-b"}, subjects=[reference()]),
        ),
        req,
    )
    assert result.status is State.INVALID_OUTPUT
    assert result.reason == "DEPENDENCY_CONTEXT_MISMATCH"


def test_preserve_typed_time_and_selected_source():
    sid = uuid4()
    req = request(
        "Count approved DNS events.",
        allow_all_sources=False,
        allowed_source_ids=(sid,),
        selected_source_id=sid,
    )
    req = req.model_copy(update={"time": TimeWindow(start_ms=1000, end_ms=2000)})
    result = run(
        ready(
            objective(
                expected="COUNT", fields={"class_uid": 4003, "source_event_type": "dns"}
            )
        ),
        req,
    )
    assert result.status is State.READY
    assert result.objectives[0].constraints.source_id == sid
    assert result.objectives[0].constraints.start_ms == 1000
    assert result.objectives[0].constraints.end_ms == 2000


@pytest.mark.parametrize(
    ("draft", "code"),
    [
        (ready(objective(), objective()), "DUPLICATE_OBJECTIVE_ID"),
        (ready(objective() | {"depends_on": ["z"]}), "INVALID_STRUCTURE"),
        (ready(objective() | {"depends_on": ["a"]}), "INVALID_STRUCTURE"),
        (
            ready(
                objective(subjects=[reference("b")]),
                objective("b", subjects=[reference()]),
            ),
            "DEPENDENCY_CYCLE",
        ),
        (
            ready(objective() | {"depends_on": ["a"]}, objective("b")),
            "INVALID_STRUCTURE",
        ),
        (
            ready(
                objective(),
                objective("b"),
                objective("c", subjects=[reference()]) | {"depends_on": ["b"]},
            ),
            "INVALID_STRUCTURE",
        ),
        (
            ready(objective(), objective("b", subjects=[reference("missing")])),
            "UNKNOWN_DEPENDENCY",
        ),
        (ready(objective(subjects=[reference()])), "SELF_DEPENDENCY"),
        (
           ready(objective(expected="COUNT"), objective("b", subjects=[reference()])),
         "UNSUPPORTED_CAPABILITY",
        ),
        (
            ready(objective() | {"constraints": {"correlation_rule": "EC.04"}}),
            "INVALID_STRUCTURE",
        ),
        (
            ready(objective(fields={"class_uid": 3002, "source_event_type": "dns"})),
            "EVENT_SELECTOR_MISMATCH",
        ),
        (
            ready(
                objective(
                    fields={"relationship_role": "SOURCE_IP", "entity_type": "Account"}
                )
            ),
            "RELATIONSHIP_ENTITY_TYPE_MISMATCH",
        ),
        (ready(objective(), objective("b")), "DUPLICATE_OBJECTIVE"),
        (ready(objective()) | {"intent": "INVESTIGATE"}, "INVALID_STRUCTURE"),
        (ready(objective()) | {"mode": "INVESTIGATION"}, "INVALID_STRUCTURE"),
        (ready(), "INVALID_READY_RESULT"),
        (ready(objective() | {"cypher": "placeholder"}), "INVALID_STRUCTURE"),
        (ready(objective()) | {"environment_id": "override"}, "INVALID_STRUCTURE"),
        (ready(objective(fields={"start_ms": "10"})), "INVALID_STRUCTURE"),
        (ready(objective(fields={"start_ms": 20, "end_ms": 10})), "INVALID_STRUCTURE"),
        ("{", "MALFORMED_JSON"),
        ('{"status":"READY","status":"READY"}', "MALFORMED_JSON"),
        ('{"status":NaN}', "MALFORMED_JSON"),
    ],
)
def test_invalid_model_output_is_not_ready(draft, code):
    result = run(draft)
    expected_status = (
        State.UNSUPPORTED if code == "UNSUPPORTED_CAPABILITY" else State.INVALID_OUTPUT
    )
    assert result.status is expected_status
    assert result.reason == code and not result.objectives


def test_fabricated_event_entity_and_goal_ids():
    event_id = str(uuid5(uuid4(), "made up"))
    digest = "a" * 64
    for kind, identifier in (("EVENT_ID", event_id), ("ENTITY_ID", digest)):
        fabricated = run(ready(objective(subjects=[literal(identifier, kind)])))
        assert fabricated.reason == "UNGROUNDED_LITERAL"
        goal = run(ready(objective() | {"goal": f"Find {identifier}"}))
        assert goal.reason == "INVALID_STRUCTURE"
    verified = run(
        ready(
            objective(
                expected="EVIDENCE_DETAILS", subjects=[literal(event_id, "EVENT_ID")]
            )
        ),
        request(f"Inspect evidence for {event_id}."),
    )
    assert verified.status is State.READY


def test_out_of_context_source_and_scope():
    sid, outside = uuid4(), uuid4()
    req = request(
        f"List DNS from {outside}",
        allow_all_sources=False,
        allowed_source_ids=(sid,),
        selected_source_id=sid,
    )
    fake = FakeClient(ready(objective(fields={"source_id": str(outside)})))
    result = QueryUnderstandingService(fake).understand(req)
    assert (
        result.reason == "SOURCE_OUTSIDE_CONTEXT"
        and result.request is req
        and len(fake.calls) == 1
    )
    assert (
        run(ready(objective(fields={"scope": "other"})), req).reason
        == "SCOPE_OUTSIDE_CONTEXT"
    )


def test_backend_dependency_is_derived_from_objective_reference():
    upstream = Objective(
        objective_id="seed",
        subjects=(),
        constraints=Constraints(),
        expected_output=Output.EVENTS,
    )
    consumer = Objective(
        objective_id="consumer",
        subjects=(
            ObjectiveSubject(
                kind="OBJECTIVE", objective_id="seed"
            ),
        ),
        constraints=Constraints(),
        expected_output=Output.OBSERVATIONS,
    )
    effective, order = validate((upstream, consumer), request("Inspect related evidence."))
    assert effective[1].referenced_objective_ids == ("seed",) and order == (
        "seed",
        "consumer",
    )


def test_scope_status_and_strict_rule():
    req = request("Find observed username demo-user.")
    result = run(ready(objective(subjects=[literal("demo-user", "USERNAME")])), req)
    assert result.status is State.READY and result.clarification is None
    blocked = run(
        ready(objective(expected="CORRELATIONS", fields={"correlation_rule": "EC.03"}))
    )
    assert (
        blocked.status is State.INVALID_OUTPUT and blocked.reason == "INVALID_STRUCTURE"
    )
    data = run(ready(objective(fields={"source_event_type": "unavailable_event"})))
    assert data.status is State.UNSUPPORTED and data.reason == "UNSUPPORTED_DATA"


def test_time_requires_grounding_and_timezone():
    result = run(ready(objective(fields={"start_ms": 111})))
    assert (
        result.status is State.NEEDS_CLARIFICATION and result.reason == "TIME_REQUIRED"
    )
    assert (
        run(ready(objective()), request("List DNS events yesterday.")).reason
        == "TIME_REQUIRED"
    )
    instant = datetime(2026, 1, 1, tzinfo=UTC)
    stamp = int(instant.timestamp() * 1000)
    req = request("List DNS events starting 2026-01-01T00:00:00Z.")
    assert run(ready(objective()), req).reason == "TIME_REQUIRED"
    assert run(ready(objective(fields={"start_ms": stamp})), req).status is State.READY
    with pytest.raises(ValidationError):
        TimeWindow(start_ms=20, end_ms=10)


@pytest.mark.parametrize(
    "question",
    [
        "Có cảnh báo từ tối qua đến giờ không?",
        "Đã có bao nhiêu cảnh báo từ đầu ca trực?",
    ],
)
def test_relative_time_requires_an_anchor_and_preserves_trusted_bounds(question):
    req = request(question)
    reply = ready(objective(fields={"source_event_type": "alert"}))
    assert run(reply, req).reason == "TIME_REQUIRED"

    window = TimeWindow(start_ms=1000, end_ms=2000)
    client = FakeClient(reply)
    trusted = req.model_copy(update={"time": window})
    result = QueryUnderstandingService(client).understand(trusted)

    assert json.loads(client.calls[0][1])["selection"]["time"] == window.model_dump()
    assert result.status is State.READY
    assert result.objectives[0].constraints.start_ms == window.start_ms
    assert result.objectives[0].constraints.end_ms == window.end_ms


def test_explicit_text_start_is_preserved_with_end_only_ui_filter():
    stamp = int(datetime(2026, 1, 1, tzinfo=UTC).timestamp() * 1000)
    end = stamp + 60_000
    req = request(
        "List DNS from 2026-01-01T00:00:00Z and list alerts without that lower bound."
    ).model_copy(update={"time": TimeWindow(end_ms=end)})
    dns = objective("dns", fields={"source_event_type": "dns"})
    alerts = objective("alerts", fields={"source_event_type": "alert"})
    assert run(ready(dns, alerts), req).reason == "TIME_REQUIRED"
    dns["constraints"]["start_ms"] = stamp
    accepted = run(ready(dns, alerts), req)
    assert accepted.status is State.READY
    assert [
        (o.constraints.start_ms, o.constraints.end_ms) for o in accepted.objectives
    ] == [
        (stamp, end),
        (None, end),
    ]


@pytest.mark.parametrize(
    ("status", "reason"),
    [
        ("NEEDS_CLARIFICATION", "AMBIGUOUS_REQUEST"),
        ("UNSUPPORTED", "UNSUPPORTED_CAPABILITY"),
    ],
)
def test_valid_non_ready_results(status, reason):
    result = run({"status": status, "objectives": [], "reason": reason})
    assert (
        result.status == status
        and result.reason == reason
        and not result.execution_order
    )


def test_invalid_output_is_not_repaired_or_retried():
    fake = FakeClient("untrusted response", ready(objective()))
    result = QueryUnderstandingService(fake).understand(request())
    assert result.status is State.INVALID_OUTPUT
    assert result.reason == "MALFORMED_JSON"
    assert len(result.attempts) == len(fake.calls) == 1
    assert "untrusted response" not in str(fake.calls[0])


@pytest.mark.parametrize(
    "code",
    [
        ErrorCode.TIMEOUT,
        ErrorCode.CONNECTION,
        ErrorCode.RATE_LIMIT,
        ErrorCode.API_FAILURE,
        ErrorCode.REFUSAL,
        ErrorCode.INCOMPLETE,
        ErrorCode.INVALID_RESPONSE,
        ErrorCode.NOT_CONFIGURED,
        ErrorCode.INPUT_LIMIT,
        ErrorCode.OUTPUT_LIMIT,
    ],
)
def test_provider_errors_separate_from_business_state(code):
    fake = FakeClient(LLMError(code, TokenUsage(total_tokens=17)))
    req = request(mode=Mode.INVESTIGATION)
    result = QueryUnderstandingService(fake).understand(req)
    assert result.status is None and result.provider_error == code
    assert (
        result.request is req
        and result.mode is Mode.INVESTIGATION
        and not result.objectives
    )
    assert result.attempts[0].total_tokens == 17 and len(fake.calls) == 1


def gemini(transport, **settings):
    config = LLMSettings(
        _env_file=None, gemini_api_key=SecretStr(uuid4().hex), **settings
    )
    return GeminiClient(config, transport=httpx.MockTransport(transport))


def test_real_sdk_encodes_stateless_structured_request_via_mock_transport():
    seen = []

    def handler(request):
        seen.append(request)
        data = json.loads(request.content)
        assert request.url.host == "generativelanguage.googleapis.com"
        assert request.url.path == "/v1beta/interactions"
        assert data["model"] == "gemini-3.5-flash-lite" and data["store"] is False
        assert data["tools"] == [] and "previous_interaction_id" not in data
        assert data["generation_config"]["max_output_tokens"] == 3072
        assert data["response_format"]["mime_type"] == "application/json"
        assert data["response_format"]["schema"]["additionalProperties"] is False
        return httpx.Response(
            200,
            json={
                "status": "completed",
                "steps": [
                    {
                        "type": "model_output",
                        "content": [
                            {
                                "type": "text",
                                "text": json.dumps(
                                    ready(
                                        objective(fields={"source_event_type": "dns"})
                                    )
                                ),
                            },
                        ],
                    }
                ],
                "usage": {
                    "total_input_tokens": 11,
                    "total_output_tokens": 7,
                    "total_tokens": 18,
                },
            },
        )

    result = QueryUnderstandingService(gemini(handler)).understand(request())
    assert (
        result.status is State.READY
        and len(seen) == 1
        and result.attempts[0].total_tokens == 18
    )


@pytest.mark.parametrize(
    ("body", "code"),
    [
        ({"status": "incomplete", "continuation_token": "mock"}, ErrorCode.INCOMPLETE),
        (
            {"status": "failed", "errors": [{"code": "SAFETY_BLOCKED"}]},
            ErrorCode.REFUSAL,
        ),
        ({"status": "completed"}, ErrorCode.INVALID_RESPONSE),
    ],
)
def test_sdk_terminal_status_without_automatic_continuation(body, code):
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, json=body)

    result = QueryUnderstandingService(gemini(handler)).understand(request())
    assert result.provider_error == code and len(seen) == 1


@pytest.mark.parametrize(
    ("status", "code"),
    [(429, "RATE_LIMIT"), (403, "AUTHENTICATION"), (503, "API_FAILURE")],
)
def test_sdk_http_failures_are_sanitized_and_not_retried(status, code, caplog):
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(
            status, json={"error": {"message": "private test payload", "code": status}}
        )

    result = QueryUnderstandingService(gemini(handler)).understand(request())
    assert result.provider_error == code and len(seen) == 1
    assert result.provider_diagnostic.stage == "provider_http"
    assert result.provider_diagnostic.http_status == status
    assert (
        "private test payload" not in result.model_dump_json()
        and "private test payload" not in caplog.text
    )


def test_q01_schema_rejection_is_diagnosed_without_echoing_provider_data(caplog):
    marker = f"private-{uuid4()}"
    seen = []

    def handler(http_request):
        seen.append(http_request.url.path)
        return httpx.Response(
            400,
            json={
                "error": {
                    "code": 400,
                    "status": "INVALID_ARGUMENT",
                    "message": f"Schema has too many states. {marker}",
                    "details": [marker],
                },
            },
        )

    result = QueryUnderstandingService(gemini(handler)).understand(request())
    error = result.provider_diagnostic
    assert seen == ["/v1beta/interactions"]
    assert result.provider_error == "API_FAILURE" and result.status is None
    assert error.exception_class == "BadRequestError" and error.http_status == 400
    assert error.provider_code == "INVALID_ARGUMENT" and error.stage == "provider_http"
    assert (
        error.message
        == "Gemini reported that the structured response schema exceeds compilation limits."
    )
    assert marker not in result.model_dump_json() and marker not in caplog.text


def test_schema_complexity_removed_at_provider_boundary_only():
    original, current = output_schema(include_grammar_bounds=True), output_schema()
    for keyword in ("maxItems", "minimum", "maximum"):
        assert f'"{keyword}"' in json.dumps(original)
        assert f'"{keyword}"' not in json.dumps(current)
    assert len(json.dumps(current)) < len(json.dumps(original))
    assert current["additionalProperties"] is False
    too_many = ready(*(objective(str_id) for str_id in [f"a{i}" for i in range(9)]))
    assert run(too_many).reason == "INVALID_STRUCTURE"
    assert run(ready(objective(fields={"status_id": -1}))).reason == "INVALID_STRUCTURE"


def test_subject_shape_derives_internal_kind_and_preserves_dependency():
    schema = output_schema()
    for shape in ("LiteralSubject", "ObjectiveSubject"):
        assert "kind" not in schema["$defs"][shape]["properties"]
    seed = objective("seed", subjects=[{"value": "dana", "value_type": "USERNAME"}])
    detail = objective("detail") | {"subjects": [{"objective_id": "seed"}]}
    result = run(ready(seed, detail), request("Find dana and show event details."))
    assert result.status is State.READY
    assert result.objectives[0].subjects[0].kind == "LITERAL"
    assert result.objectives[1].subjects[0].kind == "OBJECTIVE"
    assert result.execution_order == ("seed", "detail")
    detail["subjects"][0]["value"] = "dana"
    assert run(ready(seed, detail), request("Find dana.")).reason == "INVALID_STRUCTURE"


def test_minimal_beta_sdk_probe_serializes_like_rest_and_extracts_model_output():
    schema = {
        "type": "object",
        "properties": {"status": {"type": "string"}},
        "required": ["status"],
    }

    def handler(request):
        assert (
            request.url.path == "/v1beta/interactions"
            and "x-goog-api-key" in request.headers
        )
        assert json.loads(request.content) == {
            "model": "gemini-3.5-flash-lite",
            "input": "Emit test JSON.",
            "store": False,
            "response_format": {
                "type": "text",
                "mime_type": "application/json",
                "schema": schema,
            },
        }
        return httpx.Response(
            200,
            json={
                "status": "completed",
                "steps": [
                    {
                        "type": "model_output",
                        "content": [
                            {"type": "text", "text": '{"status":"CONNECTION_OK"}'}
                        ],
                    },
                ],
                "usage": {"total_tokens": 14},
            },
        )

    answer = gemini(handler).generate(
        "not sent", "Emit test JSON.", schema, minimal=True
    )
    assert (
        json.loads(answer.text) == {"status": "CONNECTION_OK"}
        and answer.usage.total_tokens == 14
    )


@pytest.mark.parametrize(
    ("exception", "code"),
    [
        (httpx.ReadTimeout, ErrorCode.TIMEOUT),
        (httpx.ConnectError, ErrorCode.CONNECTION),
    ],
)
def test_sdk_transport_error_mapping(exception, code):
    def handler(request):
        raise exception("private detail", request=request)

    with pytest.raises(LLMError) as exc:
        gemini(handler).generate("system", "question", {"type": "object"})
    assert exc.value.code == code and "private detail" not in str(exc.value)


def test_provider_input_byte_budget_before_transport():
    def forbidden(_request):
        pytest.fail("Budget check should prevent transmission")

    with pytest.raises(LLMError) as exc:
        gemini(forbidden, llm_input_bytes=2048).generate(
            "system", "ấ" * 1000, {"type": "object"}
        )
    assert exc.value.code == ErrorCode.INPUT_LIMIT


def test_reviewed_corpus_has_fifty_unique_cases_and_expected_criteria():
    corpus = json.loads(
        (PROJECT_ROOT / "resources/query_understanding/evaluation.json").read_bytes()
    )
    cases = corpus["cases"]
    assert (
        corpus["synthetic"] and len({case["id"] for case in cases}) == len(cases) == 50
    )
    assert set(Counter(case["category"] for case in cases).values()) == {10}
    assert all(
        case["expected"].get("objectives") or case["expected"].get("reason")
        for case in cases
    )
