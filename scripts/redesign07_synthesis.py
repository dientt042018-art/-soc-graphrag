"""Freeze local verified evidence, then separately evaluate optional synthesis."""

import argparse
import json
import re
import time
from dataclasses import asdict

from redesign07_benchmark import ApprovedClient
from soc_graphrag.api.graphrag import WorkspaceQuery, build_request
from soc_graphrag.core.config import PROJECT_ROOT, Settings
from soc_graphrag.core.llm_config import LLMSettings
from soc_graphrag.infrastructure.llm import LLMError, StructuredResponse, TokenUsage
from soc_graphrag.modules.graphrag.response_generation.generation import (
    SCHEMA,
    SYSTEM,
    redact,
)
from soc_graphrag.modules.graphrag.runtime import open_runtime
from soc_graphrag.modules.graphrag.workspace import workspace

CASES = ("U06", "U08", "U13", "U17", "U19", "U32", "U35", "U40")
EVENT_FIELDS = ("record_id", "source_event_type", "record_time_ms", "src_ip", "dst_ip", "account_label")
PAIR_FIELDS = ("seed_id", "match_id", "rule", "outcome", "reason")
ENTITY_FIELDS = ("entity_id", "identity_value", "username")


class FixedOperations:
    def __init__(self, operations):
        self.operations = operations

    def generate(self, *_args, **_kwargs):
        return StructuredResponse(json.dumps({"requests": self.operations}), TokenUsage())


def operations(cid, question):
    ip = re.search(r"\b(?:\d{1,3}\.){3}\d{1,3}\b", question)
    account = re.search(r"\bjhall\b", question, re.IGNORECASE)
    if cid in ("U06", "U08", "U13"):
        search = {"operation": "search", "event": "alert"}
        if ip:
            search["ip"] = ip.group()
        return [search, {"operation": "correlate", "seed": 0, "rule": "alert_flow"}]
    if cid == "U19":
        return [{"operation": "search", "event": "dns_activity"},
                {"operation": "correlate", "seed": 0, "rule": "dns_flow"}]
    if cid == "U32":
        return [{"operation": "search", "event": "ssh_login_accepted"},
                {"operation": "correlate", "seed": 0, "rule": "ssh_audit"}]
    if cid == "U17":
        return [{"operation": "search", "event": "http_request", "ip": ip.group()},
                *({"operation": "search", "event": event}
                  for event in ("user_auth", "user_acct", "user_start"))]
    if cid == "U35":
        return [{"operation": "search", "event": "ssh_login_accepted", "account": account.group()},
                {"operation": "search", "event": "http_request", "ip": ip.group()}]
    if cid == "U40":
        return [{"operation": "entities", "entity": "Account", "value": account.group()},
                {"operation": "traverse", "seed": 0, "role": "observed_account",
                 "event": "ssh_login_accepted"}]
    raise ValueError(cid)


def freeze():
    settings = Settings()
    cases = {c["case_id"]: c["workspace_request"] for c in json.loads(
        (PROJECT_ROOT / "data/simp01b/adjudication.json").read_text(encoding="utf-8-sig"))}
    plan = (PROJECT_ROOT / settings.graphrag_replay_plan).resolve() if settings.graphrag_replay_plan else None
    dataset = (PROJECT_ROOT / settings.graphrag_replay_dataset).resolve() if settings.graphrag_replay_dataset else None
    frozen = []
    with open_runtime(settings=settings, replay_plan=plan, replay_dataset=dataset) as runtime:
        for cid in CASES:
            body = WorkspaceQuery.model_validate({**cases[cid], "cloud_approved": True})
            request = build_request(body, runtime.catalog)
            result = workspace(runtime, request, client=FixedOperations(operations(cid, body.question)))
            response = result["response"]
            sample = {}
            for objective in response["objective_results"]:
                for fact in objective["facts"]:
                    kind = fact.get("kind")
                    fields = (EVENT_FIELDS if kind == "events" else PAIR_FIELDS if kind == "correlations"
                              else ENTITY_FIELDS if kind == "entities" else ())
                    if fields:
                        sample[fact["citation"]] = {k: fact[k] for k in fields if k in fact}
            # Keep only bounded, projected facts. Archive contents and grants never enter the file.
            bounded = {}
            for code, fact in sample.items():
                candidate = {**bounded, code: fact}
                if len(json.dumps(candidate, ensure_ascii=False).encode()) <= 9000:
                    bounded[code] = fact
            frozen.append({"case_id": cid, "payload": redact({"question": body.question,
                           "sample": bounded, "sampled": len(bounded) < len(sample)}),
                           "retrieval_status": response["status"]})
    with (PROJECT_ROOT / "data/redesign07-frozen.json").open("x", encoding="utf-8") as out:
        json.dump(frozen, out, ensure_ascii=False, indent=2)
    print(f"Frozen {len(frozen)} local evidence sets")


def synthesize():
    if not Settings().graphrag_allow_cloud:
        raise ValueError("Cloud disabled")
    settings = LLMSettings()
    if settings.llm_model != "gemini-3.5-flash-lite":
        raise ValueError("Unexpected model")
    frozen = json.loads((PROJECT_ROOT / "data/redesign07-frozen.json").read_text(encoding="utf-8"))
    client = ApprovedClient(settings, limit=8, interval=20)
    with (PROJECT_ROOT / "data/redesign07-synthesis.jsonl").open("x", encoding="utf-8") as out:
        for item in frozen:
            entry = {"case_id": item["case_id"], "retrieval_status": item["retrieval_status"]}
            started = time.monotonic()
            payload = item["payload"]
            if not payload["sample"]:
                entry["error"] = "NO_FROZEN_EVIDENCE"
            else:
                try:
                    answer = client.generate(SYSTEM, json.dumps(payload, ensure_ascii=False), SCHEMA)
                    entry["usage"] = asdict(answer.usage)
                    observations = json.loads(answer.text).get("observations")
                    if not isinstance(observations, list) or any(not isinstance(x, str) for x in observations):
                        entry["error"] = "ANALYSIS_SHAPE"
                    else:
                        entry["observations"] = redact(observations)
                        refs = [r[1:-1] for line in observations for r in re.findall(r"\[E\d+\]", line)]
                        if any(not re.search(r"\[E\d+\]", line) for line in observations):
                            entry["error"] = "ANALYSIS_MISSING_CITATION"
                        elif any(ref not in payload["sample"] for ref in refs):
                            entry["error"] = "ANALYSIS_UNKNOWN_CITATION"
                except LLMError as exc:
                    entry.update(error=exc.code.value, usage=asdict(exc.usage))
                except (ValueError, TypeError, AttributeError):
                    entry["error"] = "ANALYSIS_JSON"
            entry["elapsed_ms"] = round((time.monotonic() - started) * 1000)
            print(json.dumps(entry, ensure_ascii=False), file=out, flush=True)
        print(json.dumps({"provider_attempts": client.attempts}), file=out, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--freeze", action="store_true")
    group.add_argument("--confirm-synthesis-transfer", action="store_true")
    args = parser.parse_args()
    freeze() if args.freeze else synthesize()
