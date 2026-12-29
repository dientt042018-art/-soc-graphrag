"""Bounded supplementary retrieval remains opt-in and preserves initial evidence."""

import json
from types import SimpleNamespace
from uuid import uuid4

import pytest

from soc_graphrag.infrastructure.llm import (
    ErrorCode,
    LLMError,
    StructuredResponse,
    TokenUsage,
)
from soc_graphrag.modules.graphrag import service
from soc_graphrag.modules.graphrag.graph_retrieval import Correlate, Result, Search


@pytest.mark.parametrize(("supplementary", "analyze", "mode", "failure", "calls"), [
    (False, False, "INVESTIGATION", False, 1),
    (True, False, "QUERY", False, 1),
    (True, False, "INVESTIGATION", False, 2),
    (True, False, "INVESTIGATION", True, 2),
    (False, True, "INVESTIGATION", False, 2),
    (False, True, "INVESTIGATION", True, 2),
])
def test_optional_model_stages_and_fallback(monkeypatch, supplementary, analyze, mode, failure, calls):
    env, target, source = uuid4(), uuid4(), uuid4()
    context = SimpleNamespace(environment_id=env, graph_target_id=target, selected_source_id=source,
                              allow_all_sources=False, allowed_source_ids=(source,),
                              selected_scope="scope", allowed_scopes=("scope",))
    catalog = SimpleNamespace(resolve=lambda _: context, environments=[
        SimpleNamespace(id=env, name="lab", sources=[SimpleNamespace(id=source, name="ssh")])
    ])
    row = {"labels": ["Event"], "props": {"record_id": str(uuid4()), "source_id": str(source)}}

    class Reader:
        def __init__(self, _sync, authority):
            self.authority = authority
            self.results = []
            self.calls = 10
            self.max_reads = 100
            self.reads = {"neo4j": 0, "sqlite": 0}

        def remaining_seconds(self):
            return 30

        def run(self, op):
            if isinstance(op, Search):
                result = Result(op, "COMPLETE", {"items": [row]}, self.authority)
            else:
                assert isinstance(op, Correlate)
                result = Result(op, "EMPTY", {"seed": row, "matches": [], "seed_coverage": "UNMATCHED"},
                                self.authority)
            self.results.append(result)
            return result

    class Client:
        count = 0

        def generate(self, _instruction, payload, schema):
            self.count += 1
            if self.count == 2 and failure:
                raise LLMError(ErrorCode.API_FAILURE)
            if "paragraphs" in schema["properties"]:
                citation = next(iter(json.loads(payload)["sample"]))
                return StructuredResponse(json.dumps({"paragraphs": [
                    {"text": "The source recorded 1 alert.", "citations": [citation]},
                ]}), TokenUsage())
            requests = ([{"operation": "search", "event": "alert"}] if self.count == 1 else
                        [{"operation": "correlate", "seed": 0, "rule": "alert_flow"}])
            return StructuredResponse(json.dumps({"requests": requests}), TokenUsage())

    monkeypatch.setattr(service, "Retrieval", Reader)
    client = Client()
    request = SimpleNamespace(mode=mode, time=None, question="Explain alert")
    output = service.run(SimpleNamespace(catalog=catalog, sync=None), request, client,
                         supplementary=supplementary, analyze=analyze)
    assert client.count == calls
    assert output["metrics"]["llm_calls"] == calls
    assert row["props"]["record_id"] in str(output["projection"])
    assert output["follow_up_error"] == ("API_FAILURE" if supplementary and failure else None)
    assert output["projection"].get("answer_error") == ("API_FAILURE" if analyze and failure else None)
    assert bool(output["projection"].get("answer")) == (analyze and not failure)
