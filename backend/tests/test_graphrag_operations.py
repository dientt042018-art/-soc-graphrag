"""Behavioral contracts for the active QU B, R1 dispatcher and projection."""

from dataclasses import replace
from types import SimpleNamespace
from uuid import uuid4

import pytest

from soc_graphrag.infrastructure.llm import ErrorCode, LLMError
from soc_graphrag.modules.graphrag.graph_retrieval import (
    Aggregate,
    Authority,
    Result,
    Traverse,
)
from soc_graphrag.modules.graphrag.graph_retrieval.graph import EventFilter
from soc_graphrag.modules.graphrag.query_understanding import execute, understand
from soc_graphrag.modules.graphrag.response_generation import Branch, generate, project


@pytest.fixture
def authority():
    return Authority(str(uuid4()), str(uuid4()), (str(uuid4()),), ("scope",), 100, 200)


class Reader:
    def __init__(self, authority):
        self.authority = authority
        self.calls = []
        self.results = []

    def run(self, op):
        self.calls.append(op)
        if isinstance(op, Aggregate):
            return Result(op, "COMPLETE", {"count": 3, "groups": [], "complete": True}, self.authority)
        return Result(op, "EMPTY", {"items": [], "truncated": False}, self.authority)


def test_time_and_identity_filters_are_forwarded(authority):
    reader = Reader(authority)
    result = execute({"operation": "aggregate", "event": "ssh_login_accepted",
                      "account": "alice", "start_ms": 120, "end_ms": 150}, reader, [])
    assert result["status"] == "COMPLETE"
    op = reader.calls[0]
    assert isinstance(op, Aggregate)
    assert op.filters.observed_account == "alice"
    assert (op.filters.start_ms, op.filters.end_ms) == (120, 150)
    assert result["results"][0]["data"]["count"] == 3


def test_entity_schema_and_corrected_synthetic_sequence(authority):
    from soc_graphrag.modules.graphrag.query_understanding.understanding import ENTITY_TYPES, SPECIFIC

    branch = next(b for b in SPECIFIC["properties"]["requests"]["items"]["anyOf"]
                  if b["properties"]["operation"]["enum"] == ["entities"])
    vocabulary = branch["properties"]["entity"]["enum"]
    assert tuple(vocabulary) == ENTITY_TYPES
    assert "IP" not in vocabulary
    assert "IPAddress" in vocabulary
    reader = Reader(authority)
    assert execute({"operation": "entities", "entity": "IP"}, reader, [])["status"] == "INVALID_MODEL_OUTPUT"
    assert not reader.calls
    entities = execute({"operation": "entities", "entity": "IPAddress"}, reader, [])
    count = execute({"operation": "aggregate", "seed": 0, "distinct": "entity"}, reader, [entities])
    assert entities["status"] == "EMPTY"
    assert count["results"][0]["data"] == {"count": 0, "groups": [], "complete": True}


@pytest.mark.parametrize("raw", [
    {"operation": "search", "start_ms": 151, "end_ms": 150},
    {"operation": "search", "event": "invented"},
    {"operation": "search", "source_id": "foreign"},
    {"operation": "traverse", "seed": 0, "role": "observed_account"},
    {"operation": "correlate", "seed": -1, "rule": "alert_flow"},
])
def test_invalid_or_unbound_operations_never_read(authority, raw):
    reader = Reader(authority)
    assert execute(raw, reader, [])["status"] == "INVALID_MODEL_OUTPUT"
    assert not reader.calls


def test_dependency_empty_and_partial_are_distinct(authority):
    reader = Reader(authority)
    raw = {"operation": "traverse", "seed": 0, "role": "observed_account"}
    assert execute(raw, reader, [{"status": "EMPTY", "results": []}])["status"] == "NO_SEEDS"
    assert execute(raw, reader, [{"status": "PARTIAL", "results": []}])["status"] == "PARTIAL"
    assert not reader.calls
    earlier = [{"status": "PARTIAL", "results": [{"status": "PARTIAL", "data": {"items": [
        {"props": {"record_id": "record"}},
    ]}}]}]
    assert execute(raw, reader, earlier)["status"] == "PARTIAL"
    assert isinstance(reader.calls[0], Traverse)


def test_correlation_match_dedup_and_partial_coverage(authority):
    reader = Reader(authority)
    match = {"event": {"props": {"record_id": "match"}}}
    upstream = {"operation": "correlate", "status": "PARTIAL", "results": [
        {"status": "PARTIAL", "data": {"matches": [match], "seed_coverage": "UNCHECKED"}},
        {"status": "COMPLETE", "data": {"matches": [match]}},
        {"status": "EMPTY", "data": {"matches": [], "seed_coverage": "UNMATCHED"}},
    ]}
    result = execute({"operation": "inspect", "seed": 0, "endpoint": "correlation_match"}, reader, [upstream])
    assert result["status"] == "PARTIAL"
    assert [op.seed for op in reader.calls] == ["match"]


def test_scope_of_path_endpoint_is_rechecked_before_use(authority):
    reader = Reader(authority)
    upstream = {"operation": "traverse", "physical": True, "status": "COMPLETE", "results": [
        {"status": "COMPLETE", "data": {"items": [
            {"entity": {"props": {"entity_id": "restricted", "identity_scope": "other"}}},
        ]}},
    ]}
    result = execute({"operation": "inspect", "seed": 0, "endpoint": "path_entity"}, reader, [upstream])
    assert result["status"] == "DENIED"
    assert not reader.calls


def test_distinct_upstream_partial_publishes_observed_count_only(authority):
    reader = Reader(authority)
    pair = {"event": {"props": {"record_id": "match"}}}
    upstream = {"operation": "correlate", "status": "PARTIAL", "results": [{
        "status": "PARTIAL", "data": {"seed": {"props": {"record_id": "seed"}},
                                      "rule": "EC.03-O", "rule_version": "1", "matches": [pair, pair]},
    }]}
    summary = execute({"operation": "aggregate", "seed": 0, "distinct": "pair"}, reader, [upstream])
    assert summary["status"] == "PARTIAL"
    publication = project((Branch(summary["status"], tuple(reader.results)),), authority)
    output = publication["sections"][0]["outputs"][0]
    assert output["observed_count"] == 1 and not output["exact"]
    assert "count" not in output and output["upstream_stage"] == 1
    assert not reader.calls


def test_distinct_pair_key_preserves_direction_rule_and_version(authority):
    reader = Reader(authority)

    def verified(seed, match, rule="EC.01", version="1"):
        return {"status": "COMPLETE", "data": {
            "seed": {"props": {"record_id": seed}},
            "matches": [{"event": {"props": {"record_id": match}}}],
            "rule": rule, "rule_version": version,
        }}

    upstream = {"operation": "correlate", "status": "COMPLETE", "results": [
        verified("a", "b"), verified("a", "b"), verified("b", "a"),
        verified("a", "b", version="2"), verified("a", "b", rule="EC.02"),
    ]}
    result = execute({"operation": "aggregate", "seed": 0, "distinct": "pair"}, reader, [upstream])
    assert result["results"][0]["data"]["count"] == 4
    assert result["results"][0]["data"]["complete"]
    assert not reader.calls


def test_trusted_time_in_prompt_and_no_authority_in_model_schema(authority):
    import json

    def generate_model(system, payload, schema):
        assert json.loads(payload)["trusted_time"] == [100, 200]
        assert "Use trusted source, host and time selection as given" in system
        assert "source_id" not in str(schema)
        return SimpleNamespace(text='{"requests":[{"operation":"clarify","reason":"shift unknown"}]}', usage={})

    requests, _ = understand(generate_model, "last shift", authority, {})
    assert requests[0]["operation"] == "clarify"


def test_projection_rejects_foreign_authority_and_partial_exact_count(authority):
    op = Aggregate(EventFilter())
    foreign = Result(op, "COMPLETE", {"count": 999, "complete": True},
                     replace(authority, environment=str(uuid4())))
    partial = Result(op, "PARTIAL", {"count": 999, "complete": False}, authority)
    out = project((Branch("PARTIAL", (foreign, partial)),), authority)
    outputs = out["sections"][0]["outputs"]
    assert outputs[0]["reason"] == "AUTHORITY_MISMATCH"
    assert outputs[1]["exact"] is False
    assert "999" not in str(out)
    assert not out["citations"]


def test_provider_failure_preserves_deterministic_evidence(authority):
    class Failed:
        def generate(self, *_):
            raise LLMError(ErrorCode.API_FAILURE)

    result = Result(Aggregate(EventFilter()), "COMPLETE",
                    {"count": 3, "complete": True, "groups": []}, authority)
    out = generate("count", (Branch("COMPLETE", (result,)),), authority, analyze=True, client=Failed())
    assert out["sections"][0]["outputs"][0]["count"] == 3
    assert out["answer_error"] == "API_FAILURE"
    assert out["model_calls"] == 1
    assert len(out["citations"]) == 1


@pytest.mark.parametrize(("text", "error"), [
    ('{"paragraphs":[{"text":"claim","citations":[]}]}', "ANSWER_MISSING_CITATION"),
    ('{"paragraphs":[{"text":"claim","citations":["E999"]}]}', "ANSWER_UNKNOWN_CITATION"),
    ('{"paragraphs":[]}', "EMPTY_ANSWER"),
    ("not json", "ANSWER_JSON"),
])
def test_direct_answer_requires_a_sampled_citation(authority, text, error):
    result = Result(Aggregate(EventFilter()), "COMPLETE",
                    {"count": 3, "complete": True, "groups": []}, authority)
    client = SimpleNamespace(generate=lambda *_: SimpleNamespace(text=text, usage=__import__(
        "soc_graphrag.infrastructure.llm", fromlist=["TokenUsage"]).TokenUsage()))
    out = generate("count", (Branch("COMPLETE", (result,)),), authority, analyze=True, client=client)
    assert out["answer_error"] == error
    assert "answer" not in out
