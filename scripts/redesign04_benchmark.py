import json
import sys
from dataclasses import asdict, replace
from pathlib import Path
from time import sleep

from redesign02b_retrieval import (
    Aggregate,
    Authority,
    Correlate,
    EntitySearch,
    Retrieval,
    Search,
    Traverse,
)
from redesign03b_query import execute
from redesign03c_query import understand
from redesign04_response import Branch, generate
from soc_graphrag.api.graphrag import workspace_runtime
from soc_graphrag.core.config import Settings
from soc_graphrag.core.llm_config import LLMSettings
from soc_graphrag.infrastructure.llm import ErrorCode, GeminiClient, LLMError
from soc_graphrag.modules.graph_retrieval.graph import EventFilter
from soc_graphrag.modules.graphrag.runtime import open_runtime

root = Path("data/simp01b")
cases = {r["case_id"]: r for r in json.loads((root / "adjudication.json").read_text(encoding="utf-8-sig"))}
ground = json.loads((root / "ground-truth.json").read_text(encoding="utf-8-sig"))["cases"]
canonical = json.loads((root / "canonical-cross-check.json").read_text(encoding="utf-8-sig"))
settings = LLMSettings()
client = GeminiClient(settings)
live = "--live" in sys.argv
ids = ("U01", "U05", "U06", "U10", "U11", "U16", "U19", "U20", "U28",
       "U30", "U32", "U33", "U38", "U40", "U44", "U48")
analysis_cases = {"U16", "U20", "U32", "U33", "U38"}

class RecordingReader(Retrieval):
    def __init__(self, sync, authority):
        super().__init__(sync, authority)
        self.results = []

    def run(self, op):
        result = super().run(op)
        self.results.append(result)
        return result


class FailedProvider:
    def generate(self, *_args):
        raise LLMError(ErrorCode.API_FAILURE)


def search(subtype=None, **filters):
    return Search(EventFilter(source_event_type=subtype, **filters))


with workspace_runtime(Settings(), open_runtime) as runtime:
    audit = runtime.sync.verify_target(runtime.catalog.target_id)
    assert audit.confirmed == audit.present == 266 and not audit.findings and not audit.pending
    path = Path(f"data/redesign04-{'live' if live else 'frozen'}.jsonl")
    with path.open("x", encoding="utf-8") as log:
      for cid in (("U01", "U05", "U06", "U16", "U20", "U30", "U33", "U40", "U45", "U48") if live else ids):
        row = cases[cid]
        ctx = row["effective_context"]
        expected = ground[cid]["expected"]
        time = row["effective_time"] or {}
        selected_source = ctx.get("selected_source_id")
        selected_scope = ctx.get("selected_scope")
        authority = Authority(
            ctx["graph_target_id"], ctx["environment_id"],
            (selected_source,) if selected_source else tuple(ctx.get("allowed_source_ids") or
                (str(source.id) for source in next(env.sources for env in runtime.catalog.environments if str(env.id) == ctx["environment_id"]))),
            (selected_scope,) if selected_scope else tuple(ctx["allowed_scopes"]),
            time.get("start_ms") or 0, time.get("end_ms") or 2**53 - 1,
        )
        reader = RecordingReader(runtime.sync, authority)
        ip = "172.19.131.174"
        question = row["workspace_request"]["question"]
        attempt = {"case": cid, "expected": expected, "canonical": canonical.get(cid)}
        branches = []
        if live:
            env = next(e for e in runtime.catalog.environments if str(e.id) == authority.environment)
            selection = {"environment": env.name, "sources": [
                source.name for source in env.sources if str(source.id) in authority.sources
            ], "scopes": [scope.rsplit(":", 2)[-2:] for scope in authority.scopes]}
            try:
                requests, usage = understand(client, question, authority, selection, "B")
                attempt.update(requests=requests, qu_usage=asdict(usage))
                earlier = []
                for request in requests:
                    start = len(reader.results)
                    result = execute(request, reader, earlier)
                    earlier.append(result)
                    branches.append(Branch(result["status"], tuple(reader.results[start:]), result.get("reason")))
            except LLMError as exc:
                branches.append(Branch("ERROR", reason=exc.code.value))
                attempt["qu_error"] = exc.code.value
            except (ValueError, TypeError) as exc:
                branches.append(Branch("ERROR", reason="INVALID_MODEL_OUTPUT"))
                attempt["qu_error"] = type(exc).__name__
        else:
            ops = {
                "U01": [Aggregate(EventFilter(source_event_type="alert"))],
                "U05": [search("http_request", observed_ip=ip)],
                "U06": [search("alert", observed_ip=ip)],
                "U10": [Aggregate(EventFilter(), group_by="source_event_type")],
                "U11": [Aggregate(EventFilter(source_event_type="http_request", observed_ip="192.0.2.42"), exists=True)],
                "U16": [search("http_request"), search(class_uid=3002)],
                "U19": [search("dns")], "U20": [search("alert", observed_ip=ip)],
                "U28": [EntitySearch("Account", "ait")],
                "U30": [Aggregate(EventFilter(source_event_type="user_acct", status_id=1))],
                "U32": [search("ssh_login_accepted")],
                "U33": [search("ssh_login_accepted", observed_account="jhall")],
                "U38": [search(class_uid=3002, observed_account="jhall")],
                "U40": [EntitySearch("Account", "jhall")],
                "U44": [search(class_uid=3002, observed_account="jhall")],
                "U48": [],
            }[cid]
            for op in ops:
                result = reader.run(op)
                branches.append(Branch(result.status, (result,)))
            rule = {"U06": "EC.01", "U19": "EC.02", "U20": "EC.01",
                    "U32": "EC.03-O", "U33": "EC.03-O"}.get(cid)
            if rule or cid == "U40":
                for item in reader.results[0].data.get("items", []):
                    props = item["props"]
                    op = Correlate(props["record_id"], rule) if rule else Traverse(
                        props["entity_id"], "in", "HAS_ACCOUNT",
                        event_filter=EventFilter(source_event_type="ssh_login_accepted"))
                    result = reader.run(op)
                    branches.append(Branch(result.status, (result,)))
            if cid == "U48":
                branches.append(Branch("UNSUPPORTED", reason="DNS metadata does not contain packet payload."))
        attempt["frozen_input"] = [asdict(branch) for branch in branches]
        attempt["response"] = generate(question, tuple(branches), authority,
                                       analyze=live and cid in analysis_cases, client=client)
        if not live and cid in ("U05", "U16", "U19", "U20"):
            partial = (*branches, Branch("ERROR", reason="INDEPENDENT_READ_FAILED"))
            attempt["fallback"] = generate(question, partial, authority, analyze=True,
                                           client=FailedProvider(), max_context_bytes=12000)
        if not live and cid == "U05":
            page = reader.run(replace(ops[0], limit=2))
            attempt["limited_page"] = generate(question, (Branch(page.status, (page,)),), authority)
        print(json.dumps(attempt, ensure_ascii=False), file=log, flush=True)
        print(cid, [b.status for b in branches], attempt["response"].get("analysis_error"), flush=True)
        if live:
            sleep(4)
