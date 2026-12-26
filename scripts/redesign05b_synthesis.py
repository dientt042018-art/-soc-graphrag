"""Classify malformed synthesis using frozen evidence and a local canned provider."""
import json
from pathlib import Path

from soc_graphrag.experimental_graphrag.graph_retrieval import Authority, Result, Search
from soc_graphrag.experimental_graphrag.response_generation import Branch, generate
from soc_graphrag.infrastructure.llm import StructuredResponse, TokenUsage
from soc_graphrag.modules.graph_retrieval.graph import EventFilter


class Canned:
    def __init__(self, output):
        self.output = output

    def generate(self, *_args):
        return StructuredResponse(self.output, TokenUsage())


line = next(json.loads(line) for line in Path("data/redesign04-frozen.jsonl").read_text(
    encoding="utf-8").splitlines() if json.loads(line)["case"] == "U05")
saved = line["frozen_input"][0]["results"][0]
host = Authority(**saved["authority"])
op = Search(EventFilter(**saved["operation"]["filters"]))
branches = (Branch("COMPLETE", (Result(op, "COMPLETE", saved["data"], host),)),)
reference = generate("Timeline", branches, host)
checks = {}
for text, expected in (
    ("{", "ANALYSIS_JSON"),
    ('{"observations":5}', "ANALYSIS_SHAPE"),
    ('{"observations":["Observation without pointer"]}', "ANALYSIS_MISSING_CITATION"),
    ('{"observations":["Unknown [E9999]"]}', "ANALYSIS_UNKNOWN_CITATION"),
):
    actual = generate("Timeline", branches, host, analyze=True, client=Canned(text))
    assert actual["analysis_error"] == expected
    assert actual["sections"] == reference["sections"] and actual["citations"] == reference["citations"]
    checks[expected] = True
actual = generate("Timeline", branches, host, analyze=True, client=Canned(""), max_context_bytes=1)
assert actual["analysis_error"] == "CONTEXT_LIMIT" and actual["model_calls"] == 0
assert actual["sections"] == reference["sections"] and actual["citations"] == reference["citations"]
checks["CONTEXT_LIMIT"] = True
Path("data/redesign05b-synthesis.json").write_text(json.dumps(checks, indent=2), encoding="utf-8")
print(checks)
