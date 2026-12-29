import json
import sys
from dataclasses import asdict
from pathlib import Path
from time import perf_counter, sleep

from redesign02b_retrieval import Authority, Retrieval
from redesign03b_query import execute
from redesign03c_query import understand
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
schedule += [(cid, "repeat") for cid in ("U10", "U19", "U23", "U28", "U30", "U33", "U40", "U41", "U45", "U48")]
schedule += [(cid, "held_out") for cid in held]
novel = {
    "U40": "Tra các định danh Account mang nhãn jhall trên từng máy, rồi liệt kê riêng các sự kiện SSH thành công của từng định danh trong selection.",
    "U19": "Trong khoảng đang xem, đếm riêng các bản ghi DNS rồi truy các cặp DNS và flow được xác minh theo rule.",
    "U29": "Với máy chủ đã chọn, có xác thực thất bại nào không? Chỉ cần kiểm tra tồn tại.",
}
schedule += [(cid, "novel") for cid in novel]
temporal = {
    "absolute": "Chỉ liệt kê HTTP từ IP 172.19.131.174 trong khoảng UTC 2022-01-24 03:50:00 đến 03:57:00.",
    "anchored_relative": "Chỉ liệt kê HTTP từ IP 172.19.131.174 trong 7 phút đầu kể từ lúc bắt đầu cửa sổ đã chọn.",
}
temporal_only = "--temporal" in sys.argv
if temporal_only:
    schedule = [("U05", group) for group in temporal]
schedule = [(cid, group, arm) for index, (cid, group) in enumerate(schedule)
            for arm in (("A", "B") if index % 2 == 0 else ("B", "A"))]
with workspace_runtime(Settings(), open_runtime) as runtime, Path("data/redesign03c-live.jsonl").open("a" if temporal_only else "x", encoding="utf-8") as log:
    audit = runtime.sync.verify_target(runtime.catalog.target_id)
    assert audit.confirmed == audit.present == 266 and not audit.findings and not audit.pending
    for cid, group, arm in schedule:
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
        temporal_window = None
        if temporal_only:
            question = temporal[group]
            temporal_window = [authority.start_ms, authority.start_ms + 7 * 60 * 1000]
            expected = {**expected, "candidate_evidence": [
                item for item in expected["candidate_evidence"]
                if temporal_window[0] <= item["time"] <= temporal_window[1]
            ]}
        attempt = {"case": cid, "group": group, "arm": arm, "question": question, "authority": asdict(authority),
                   "expected": expected, "temporal_window": temporal_window, "canonical": canonical.get(cid), "model": settings.llm_model}
        started = perf_counter()
        try:
            env = next(e for e in runtime.catalog.environments if str(e.id) == authority.environment)
            selection = {"environment": env.name, "sources": [
                source.name for source in env.sources if str(source.id) in authority.sources
            ], "scopes": [scope.rsplit(":", 2)[-2:] for scope in authority.scopes]}
            requests, usage = understand(client, question, authority, selection, arm)
            attempt["requests"], attempt["usage"] = requests, asdict(usage)
            results = []
            for request in requests:
                results.append(execute(request, reader, results))
            attempt["results"] = results
        except LLMError as exc:
            attempt["provider_error"] = exc.code.value
            attempt["provider_diagnostic"] = asdict(exc.diagnostic) if exc.diagnostic else None
        except (ValueError, TypeError) as exc:
            attempt["invalid_output"] = str(exc)
        attempt["seconds"] = perf_counter() - started
        print(json.dumps(attempt, ensure_ascii=False, default=str), file=log, flush=True)
        print(arm, cid, group, attempt.get("provider_error") or attempt.get("invalid_output") or
              [result["status"] for result in attempt["results"]], flush=True)
        sleep(2)
