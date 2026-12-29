import json

import pytest
from test_int10e_response_generation import Client, fixture, generate_response, service

from soc_graphrag.modules.response_generation.context_builder import _GRAPH_ID, _SECRET
from soc_graphrag.modules.response_generation.models import ANSWER_CHARS, FINDING_CHARS


def reply(**changes):
    return json.dumps(
        {
            "answer": "Chữ ký 2024364 và cặp Alert–Flow EC.01 hỗ trợ H01 [E1].",
            "findings": [],
        }
        | changes
    )


@pytest.mark.parametrize("separator", ["\n", "\r\n", "\t"])
def test_investigation_accepts_normal_display_whitespace(separator):
    response = generate_response(
        service(
            Client(
                reply(
                    answer=f"IP 172.19.131.174 có cảnh báo Suricata.{separator}Xem [E1] và H01.",
                    findings=[
                        {
                            "text": f"Chữ ký 2024364.{separator}Cặp EC.01 hỗ trợ giả thuyết.",
                            "citations": ["E1"],
                            "hypothesis": "H01",
                        }
                    ],
                )
            )
        ),
        fixture("UC.01"),
    )
    assert response.status == "GENERATED"
    assert (
        separator in response.answer and response.assessments[0].status == "SUPPORTED"
    )


@pytest.mark.parametrize(
    ("changes", "issue", "field"),
    [
        ({"answer": "   "}, "EMPTY_TEXT", "answer"),
        (
            {"answer": "x " * (ANSWER_CHARS // 2) + "x"},
            "STRING_TOO_LONG",
            "answer",
        ),
        (
            {"answer": "Event 00000000-0000-5000-8000-000000000001."},
            "GRAPH_ID_DETECTED",
            "answer",
        ),
        (
            {
                "findings": [
                    {
                        "text": "Authorization:\r\nBearer synthetic-value",
                        "citations": ["E1"],
                        "hypothesis": "H01",
                    }
                ]
            },
            "SECRET_PATTERN_DETECTED",
            "findings.[].text",
        ),
        ({"answer": "password=synthetic-value"}, "SECRET_PATTERN_DETECTED", "answer"),
        ({"answer": "Dòng\rviết đè"}, "SECRET_PATTERN_DETECTED", "answer"),
        ({"answer": "Dòng\x1bđiều khiển"}, "SECRET_PATTERN_DETECTED", "answer"),
        (
            {"answer": "Xem https://example.invalid/"},
            "SECRET_PATTERN_DETECTED",
            "answer",
        ),
    ],
)
def test_unsafe_output_has_sanitized_reason(changes, issue, field):
    response = generate_response(service(Client(reply(**changes))), fixture("UC.01"))
    assert response.fallback_reason == (
        "INVALID_STRUCTURE" if issue == "STRING_TOO_LONG" else "UNSAFE_OUTPUT"
    )
    detail = response.generation.validation
    assert (detail.issue, detail.field) == (issue, field)
    assert "synthetic-value" not in detail.model_dump_json()
    assert "00000000" not in detail.model_dump_json()
    if issue == "STRING_TOO_LONG":
        assert detail.limit == ANSWER_CHARS


@pytest.mark.parametrize(
    "text",
    [
        "IPv4 172.19.131.174 và IPv6 2001:db8::10.",
        "Suricata SID 2024364, HTTP 404, cổng 443.",
        "OpenSSH, USER_AUTH, 2026-01-01T09:00:00+00:00.",
        "EC.01 hỗ trợ H01 theo heuristic.",
        "Tên máy chủ sensor.example.invalid và nhãn svc_web.",
    ],
)
def test_common_soc_literals_are_accepted(text):
    assert not _GRAPH_ID.search(text) and not _SECRET.search(text)
    assert (
        generate_response(
            service(Client(reply(answer=f"{text} [E1]"))), fixture("UC.01")
        ).status
        == "GENERATED"
    )


def test_digest_and_input_screen_remain_strict():
    assert _GRAPH_ID.search("evidence " + "a" * 64)
    assert _SECRET.search("Bearer synthetic-value")
    assert _SECRET.search("password=synthetic-value")
    assert _SECRET.search("question\r\ntelemetry")
    assert _SECRET.search("x" * 40)


def test_character_bounds_match_prompt_and_keep_schema_enforcement():
    reasoning = fixture("UC.01")
    answer = "x " * (ANSWER_CHARS // 2)
    finding = "x " * (FINDING_CHARS // 2)
    client = Client(
        reply(
            answer=answer,
            findings=[{"text": finding, "citations": ["E1"], "hypothesis": "H01"}],
        )
    )
    assert generate_response(service(client), reasoning).status == "GENERATED"
    assert f"answer within {ANSWER_CHARS}" in client.calls[0][0]
    bad = generate_response(
        service(
            Client(
                reply(
                    findings=[
                        {
                            "text": finding + "x",
                            "citations": ["E1"],
                            "hypothesis": "H01",
                        },
                    ]
                )
            )
        ),
        reasoning,
    )
    assert bad.fallback_reason == "INVALID_STRUCTURE"
    assert bad.generation.validation.field == "findings.[].text"
    assert bad.generation.validation.limit == FINDING_CHARS
