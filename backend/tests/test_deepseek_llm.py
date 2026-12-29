import json

import httpx
import pytest

from soc_graphrag.core.llm_config import LLMSettings
from soc_graphrag.infrastructure.llm import DeepSeekClient, ErrorCode, LLMError
from soc_graphrag.modules.graphrag.query_understanding.understanding import (
    PARAMETERS,
    SPECIFIC,
    execute,
    understand,
)


def settings(**overrides):
    return LLMSettings(DEEPSEEK_API_KEY="test-only", **overrides)


def response_body(text='{"requests":[{"operation":"search","event":"alert"}]}', status="completed"):
    return {
        "id": "resp_test", "object": "response", "created_at": 1,
        "model": "deepseek-flash", "status": status,
        "output": [
            {"type": "reasoning", "id": "reason_test", "summary": []},
            {"type": "message", "id": "msg_test", "role": "assistant", "status": "completed",
             "content": [{"type": "output_text", "text": text, "annotations": []}]},
        ],
        "usage": {"input_tokens": 20, "output_tokens": 12, "total_tokens": 32,
                  "input_tokens_details": {"cached_tokens": 5},
                  "output_tokens_details": {"reasoning_tokens": 8}},
    }


def client_for(handler, **overrides):
    return DeepSeekClient(settings(**overrides), transport=httpx.MockTransport(handler))


def test_operation_schema_preserves_local_contract():
    alternatives = SPECIFIC["properties"]["requests"]["items"]["anyOf"]
    assert len(alternatives) == len(PARAMETERS) + 1
    for branch in alternatives:
        operation = branch["properties"]["operation"]["enum"][0]
        fields, required = PARAMETERS[operation]
        assert branch["additionalProperties"] is False
        if operation == "aggregate":
            fields, required = (("seed", "distinct"), ("seed", "distinct")) if "seed" in branch["properties"] else (
                tuple(field for field in fields if field not in ("seed", "distinct")), ())
        assert set(branch["properties"]) == {"operation", *fields}
        assert set(branch["required"]) == {"operation", *required}


def test_responses_schema_and_usage():
    requests = []

    def handler(request):
        requests.append(request)
        body = json.loads(request.content)
        assert str(request.url) == "https://api.deepseek.com/responses"
        assert body["model"] == "deepseek-flash"
        assert body["reasoning"] == {"effort": "high"}
        assert body["text"]["format"] == {"type": "json_schema", "name": "graphrag_output", "schema": SPECIFIC}
        assert body["store"] is False
        assert body["instructions"] == "synthetic"
        return httpx.Response(200, json=response_body())

    result = client_for(handler).generate("synthetic", "test", SPECIFIC)
    assert len(requests) == 1
    assert json.loads(result.text)["requests"][0]["operation"] == "search"
    assert (result.usage.input_tokens, result.usage.output_tokens, result.usage.total_tokens) == (20, 12, 32)
    assert (result.usage.reasoning_tokens, result.usage.cached_input_tokens) == (8, 5)


@pytest.mark.parametrize(("status", "code"), [
    (400, ErrorCode.API_FAILURE), (401, ErrorCode.AUTHENTICATION),
    (403, ErrorCode.AUTHENTICATION), (429, ErrorCode.RATE_LIMIT), (500, ErrorCode.API_FAILURE),
])
def test_http_errors_are_not_retried(status, code):
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(status, json={"error": {"message": "sensitive diagnostic"}})

    with pytest.raises(LLMError) as exc:
        client_for(handler).generate("system", "text", SPECIFIC)
    assert exc.value.code == code
    assert exc.value.diagnostic.http_status == status
    assert "sensitive" not in str(exc.value.diagnostic)
    assert len(calls) == 1


def test_timeout_and_local_limits():
    calls = []

    def handler(request):
        calls.append(request)
        raise httpx.ReadTimeout("timeout", request=request)

    client = client_for(handler)
    with pytest.raises(LLMError) as exc:
        client.generate("system", "text", SPECIFIC)
    assert exc.value.code == ErrorCode.TIMEOUT
    assert len(calls) == 1
    with pytest.raises(LLMError) as exc:
        client.generate("system", "text", SPECIFIC, timeout_seconds=0)
    assert exc.value.code == ErrorCode.TIMEOUT
    assert len(calls) == 1


@pytest.mark.parametrize(("body", "code"), [
    (response_body(status="incomplete"), ErrorCode.INCOMPLETE),
    (response_body(status="failed"), ErrorCode.API_FAILURE),
    (response_body(text=""), ErrorCode.INVALID_RESPONSE),
])
def test_unusable_responses(body, code):
    with pytest.raises(LLMError) as exc:
        client_for(lambda _: httpx.Response(200, json=body)).generate("system", "text", SPECIFIC)
    assert exc.value.code == code
    assert exc.value.usage.reasoning_tokens == 8


def test_refusal_is_not_published():
    body = response_body()
    body["output"][1]["content"] = [{"type": "refusal", "refusal": "sensitive provider text"}]
    with pytest.raises(LLMError) as exc:
        client_for(lambda _: httpx.Response(200, json=body)).generate("system", "text", SPECIFIC)
    assert exc.value.code == ErrorCode.REFUSAL
    assert "sensitive" not in str(exc.value.diagnostic)


def test_invalid_json_and_local_operation_validation():
    from types import SimpleNamespace

    authority = SimpleNamespace(start_ms=0, end_ms=1)
    client = client_for(lambda _: httpx.Response(200, json=response_body(text="{")))
    with pytest.raises(ValueError):
        understand(client.generate, "test", authority, {})
    invalid = {"operation": "correlate", "seed": 3, "rule": "alert_flow", "unexpected": True}
    result = execute(invalid, None, [])
    assert result["status"] == "INVALID_MODEL_OUTPUT"
    result = execute({"operation": "correlate", "seed": 3, "rule": "alert_flow"}, None, [])
    assert result["status"] == "INVALID_MODEL_OUTPUT"


def test_missing_key_and_output_limit():
    calls = []
    client = DeepSeekClient(LLMSettings(DEEPSEEK_API_KEY=""), transport=httpx.MockTransport(
        lambda request: calls.append(request)))
    with pytest.raises(LLMError) as exc:
        client.generate("system", "text", SPECIFIC)
    assert exc.value.code == ErrorCode.NOT_CONFIGURED
    assert not calls
    client = client_for(lambda _: httpx.Response(200, json=response_body(text="x" * 300)),
                        llm_output_bytes=256)
    with pytest.raises(LLMError) as exc:
        client.generate("system", "text", SPECIFIC)
    assert exc.value.code == ErrorCode.OUTPUT_LIMIT
