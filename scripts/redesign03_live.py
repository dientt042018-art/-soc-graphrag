import json
import sys
from dataclasses import asdict
from pathlib import Path
from time import perf_counter, sleep

from redesign02b_retrieval import Authority, Retrieval
from redesign03_query import execute, understand
from soc_graphrag.api.graphrag import workspace_runtime
from soc_graphrag.core.config import Settings
from soc_graphrag.core.llm_config import LLMSettings
from soc_graphrag.infrastructure.llm import GeminiClient, LLMError
from soc_graphrag.modules.graphrag.runtime import open_runtime

root = Path("data/simp01b")
cases = {r["case_id"]: r for r in json.loads((root / "adjudication.json").read_text(encoding="utf-8-sig"))}
ground = json.loads((root / "ground-truth.json").read_text(encoding="utf-8-sig"))["cases"]
canonical = json.loads((root / "canonical-cross-check.json").read_text(encoding="utf-8-sig"))
ids = ["U01", "U02", "U05", "U06", "U10", "U11", "U16", "U19", "U22", "U23", "U28", "U29", "U30", "U32", "U33", "U40", "U41", "U44", "U45", "U48"]
held = {
    "U05": "Xếp theo thời gian các bản ghi truy cập HTTP từ IP 172.19.131.174 trong cửa sổ đang xem.",
    "U16": "Cho xem riêng log web và log xác thực. Giữ kết quả từng nhóm độc lập.",
    "U30": "Đếm các bản ghi Linux Audit kiểm tra tài khoản thành công trong phạm vi hiện tại.",
}
settings = LLMSettings()
client = GeminiClient(settings)
print(settings.llm_model, flush=True)
schedule = [(cid, "main") for cid in ids]
schedule += [(cid, "repeat") for cid in ("U23", "U28", "U30", "U40")]
schedule += [(cid, "held_out") for cid in held]
novel = {
    "U06": "Trong phạm vi này, trước hết đếm cảnh báo có IP 172.19.131.174. Sau đó, liệt kê riêng từng cảnh báo có IP đó và tra luồng tương ứng theo quy tắc đối chiếu Alert–Flow.",
    "U16": "Kiểm tra chỉ xem có dữ liệu HTTP và có dữ liệu xác thực trong phạm vi hiện tại hay không, trả hai câu trả lời có hoặc không riêng biệt.",
}
extra = "--novel" in sys.argv
if extra:
    schedule = [(cid, "novel") for cid in novel]
with workspace_runtime(Settings(), open_runtime) as runtime, Path("data/redesign03-live.jsonl").open("a" if extra else "x", encoding="utf-8") as log:
    audit = runtime.sync.verify_target(runtime.catalog.target_id)
    assert audit.confirmed == audit.present == 266 and not audit.findings and not audit.pending
    for cid, group in schedule:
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
        reader = Retrieval(runtime.sync, authority)
        question = {"novel": novel, "held_out": held}.get(group, {}).get(
            cid, row["workspace_request"]["question"]
        )
        if group == "novel":
            expected = {"candidate_evidence": expected["candidate_evidence"],
                        "semantic_rubric": "Separate count and canonical pairs" if cid == "U06"
                        else "Two independent positive EXISTS results"}
        attempt = {"case": cid, "group": group, "question": question, "authority": asdict(authority),
                   "expected": expected, "canonical": canonical.get(cid), "model": settings.llm_model}
        started = perf_counter()
        try:
            requests, usage = understand(client, question, authority)
            attempt["requests"], attempt["usage"] = requests, asdict(usage)
            results = []
            for request in requests:
                results.append(execute(request, reader, results))
            attempt["results"] = results
        except LLMError as exc:
            attempt["provider_error"] = exc.code.value
        except (ValueError, TypeError) as exc:
            attempt["invalid_output"] = str(exc)
        attempt["seconds"] = perf_counter() - started
        print(json.dumps(attempt, ensure_ascii=False, default=str), file=log, flush=True)
        print(cid, group, attempt.get("provider_error") or attempt.get("invalid_output") or
              [result["status"] for result in attempt["results"]], flush=True)
        sleep(4)
