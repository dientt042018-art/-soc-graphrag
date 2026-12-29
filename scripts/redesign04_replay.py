"""Replay serialized R1 fixtures through Gemini without QU or a graph call."""
import json
from pathlib import Path
from time import sleep

from redesign02b_retrieval import (
    Aggregate,
    Authority,
    Correlate,
    EntitySearch,
    Result,
    Search,
    Traverse,
)
from redesign04_response import Branch, generate
from soc_graphrag.core.llm_config import LLMSettings
from soc_graphrag.infrastructure.llm import GeminiClient
from soc_graphrag.modules.graph_retrieval.graph import EventFilter

root = Path("data")
records = [json.loads(line) for line in (root / "redesign04-frozen.jsonl").read_text(encoding="utf-8").splitlines()]
questions = {item["case_id"]: item["workspace_request"]["question"] for item in json.loads(
    (root / "simp01b/adjudication.json").read_text(encoding="utf-8-sig"))}
settings = LLMSettings()
client = GeminiClient(settings)


def restore(raw, authority):
    values = raw["operation"].copy()
    if "filters" in values:
        values["filters"] = EventFilter(**values["filters"])
    if values.get("event_filter") is not None:
        values["event_filter"] = EventFilter(**values["event_filter"])
    kind = (Correlate if "rule" in values else Traverse if "direction" in values
            else EntitySearch if "kind" in values else Aggregate if "group_by" in values else Search)
    return Result(kind(**values), raw["status"], raw["data"], authority, raw["limitation"])


log = root / "redesign04-frozen-synthesis.jsonl"
done = {json.loads(line)["case"] for line in log.read_text(encoding="utf-8").splitlines()} if log.exists() else set()
with log.open("a", encoding="utf-8") as output:
    for record in records:
        cid = record["case"]
        if cid in done or cid not in {"U19", "U20", "U33", "U38"}:
            continue
        authority = Authority(**record["response"]["authority"])
        branches = tuple(Branch(raw["status"], tuple(restore(item, authority) for item in raw["results"]),
                                raw["reason"]) for raw in record["frozen_input"])
        actual = generate(questions[cid], branches, authority, analyze=True, client=client, max_context_bytes=10000)
        assert actual["sections"] == record["response"]["sections"]
        assert actual["citations"] == record["response"]["citations"]
        print(json.dumps({"case": cid, "model": settings.llm_model, "response": actual}, ensure_ascii=False),
              file=output, flush=True)
        print(cid, actual.get("analysis_error"), len(actual["observations"]), flush=True)
        sleep(4)
