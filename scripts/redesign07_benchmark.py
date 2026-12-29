"""Workspace A/B benchmark. Requires explicit approval for the documented payload."""

import argparse
import hashlib
import json
import re
import time
from contextlib import nullcontext

from fastapi.testclient import TestClient
from soc_graphrag.api.graphrag import (
    WorkspaceQuery,
    build_request,
    runtime_factory,
    service_factory,
)
from soc_graphrag.core.config import PROJECT_ROOT, Settings
from soc_graphrag.core.llm_config import LLMSettings
from soc_graphrag.infrastructure.llm import GeminiClient
from soc_graphrag.main import create_app
from soc_graphrag.modules.graphrag.runtime import open_runtime
from soc_graphrag.modules.graphrag.workspace import workspace

HELD_OUT = (
    ("U06", "H01", "Với IP {ip}, hãy ghép từng cảnh báo với luồng tương ứng và nêu căn cứ ghép."),
    ("U08", "H02", "Trong các cảnh báo của máy đã chọn, cảnh báo nào chia sẻ cùng một luồng? Hãy giữ riêng từng cặp."),
    ("U10", "H03", "Tách hoạt động mạng theo loại tại máy đã chọn, rồi đếm bản ghi của mỗi loại."),
    ("U17", "H04", "Đặt yêu cầu HTTP của IP {ip} cạnh các bản ghi Linux Audit theo thời gian. Điều gì còn thiếu để kết luận liên quan?"),
    ("U28", "H05", "Tên {account} được quan sát trong những phạm vi máy chủ nào? Giữ từng danh tính riêng và đối chiếu hoạt động gắn với nó."),
    ("U40", "H06", "Với tên {account}, đối chiếu hoạt động SSH theo từng danh tính máy chủ. Có đủ căn cứ kết luận cùng một người không?"),
)


class ApprovedClient(GeminiClient):
    """Count attempts and space calls, including failures. Never retry."""

    def __init__(self, settings, *, limit=150, interval=8):
        super().__init__(settings)
        self.attempts = 0
        self.last_start = None
        self.limit = limit
        self.interval = interval

    def generate(self, *args, **kwargs):
        if self.attempts >= self.limit:
            raise RuntimeError("APPROVED_CALL_BUDGET_EXHAUSTED")
        if self.last_start is not None:
            time.sleep(max(0, self.interval - (time.monotonic() - self.last_start)))
        self.attempts += 1
        self.last_start = time.monotonic()
        return super().generate(*args, **kwargs)


def snapshot(runtime, environments, sources):
    """Read-only fingerprint of the selected graph records and their stored edges."""
    digest = hashlib.sha256()
    identity, marker, _ = runtime.sync.target.inspect()
    digest.update(json.dumps([identity.id, str(marker)], sort_keys=True).encode())
    count = 0
    with runtime.sync.target.driver.session(database=runtime.sync.target.database,
                                            default_access_mode="READ") as session:
        rows = session.run(
            "MATCH (e:Event) WHERE e.environment_id IN $env AND e.source_id IN $src "
            "OPTIONAL MATCH (e)-[r]->(n) "
            "RETURN properties(e) AS event, labels(e) AS labels, type(r) AS role, "
            "properties(r) AS edge, properties(n) AS node, labels(n) AS node_labels "
            "ORDER BY e.record_id, r.rel_id",
            env=sorted(environments), src=sorted(sources),
        )
        for row in rows:
            data = json.dumps(dict(row), sort_keys=True, default=str, ensure_ascii=False).encode()
            digest.update(len(data).to_bytes(8, "big"))
            digest.update(data)
            count += 1
    return {"sha256": digest.hexdigest(), "graph_rows": count}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--confirm-cloud-transfer", action="store_true")
    parser.add_argument("--preflight", action="store_true")
    parser.add_argument("--stability", action="store_true",
                        help="Separate A/B repeat of four approved complex questions")
    parser.add_argument("--heldout", action="store_true", help="Separate six-question held-out A/B")
    args = parser.parse_args()
    if args.stability and args.heldout:
        parser.error("Select only one separate evaluation")
    if not args.preflight and not args.confirm_cloud_transfer:
        parser.error("Explicit A/B cloud transfer approval is required")
    settings, llm = Settings(), LLMSettings()
    if not settings.graphrag_allow_cloud:
        parser.error("Workspace cloud access is disabled in configuration")
    if llm.llm_model != "gemini-3.5-flash-lite":
        parser.error("Configured model differs from the approved model")
    if not llm.gemini_api_key.get_secret_value().strip():
        parser.error("Gemini is not configured")
    cases = {row["case_id"]: row for row in json.loads(
        (PROJECT_ROOT / "data/simp01b/adjudication.json").read_text(encoding="utf-8-sig")
    )}
    ids = [f"U{i:02}" for i in range(1, 51)]
    if not all(cid in cases for cid in ids):
        parser.error("Corpus is incomplete")
    requests = {cid: {**cases[cid]["workspace_request"], "cloud_approved": True} for cid in ids}
    plan = (PROJECT_ROOT / settings.graphrag_replay_plan).resolve() if settings.graphrag_replay_plan else None
    dataset = (PROJECT_ROOT / settings.graphrag_replay_dataset).resolve() if settings.graphrag_replay_dataset else None
    with open_runtime(settings=settings, replay_plan=plan, replay_dataset=dataset) as runtime:
        contexts = [runtime.catalog.resolve(build_request(WorkspaceQuery.model_validate(requests[cid]),
                                                        runtime.catalog)) for cid in ids]
        environments = {str(c.environment_id) for c in contexts}
        sources = {str(s) for c in contexts for s in (
            (c.selected_source_id,) if c.selected_source_id else c.allowed_source_ids
        )}
        if any(c.allow_all_sources and not c.selected_source_id for c in contexts):
            sources.update(str(s.id) for e in runtime.catalog.environments
                           if str(e.id) in environments for s in e.sources)
        before = snapshot(runtime, environments, sources)
        print(json.dumps({"cases": len(ids), "model": llm.llm_model, "snapshot": before}), flush=True)
        if args.preflight:
            return
        app = create_app(settings)
        app.state.infrastructure = type("LocalInfrastructure", (), {"sqlite": None})()
        if args.stability or args.heldout:
            previous = (PROJECT_ROOT / "data/redesign07-ab.jsonl").read_text(encoding="utf-8")
            receipt = json.loads(previous.splitlines()[-1])
            if receipt.get("provider_attempts") != 100:
                parser.error("Expected completed primary run with 100 calls")
            if receipt.get("snapshot_after") != before:
                parser.error("Graph snapshot changed since primary run")
        client = ApprovedClient(llm, limit=16 if args.stability else 12 if args.heldout else 150,
                                interval=20 if args.stability or args.heldout else 8)
        app.dependency_overrides[runtime_factory] = lambda: lambda **_: nullcontext(runtime)
        app.dependency_overrides[service_factory] = lambda: (
            lambda rt: lambda request, **kw: workspace(rt, request, client=client, **kw)
        )
        output = PROJECT_ROOT / ("data/redesign07-stability.jsonl" if args.stability else
                                 "data/redesign07-heldout.jsonl" if args.heldout else
                                 "data/redesign07-ab.jsonl")
        scheduled = ["U06", "U08", "U13", "U19"] if args.stability else ids
        if args.heldout:
            scheduled = []
            for base, hid, template in HELD_OUT:
                question = requests[base]["question"]
                ip = re.search(r"\b(?:\d{1,3}\.){3}\d{1,3}\b", question)
                account = re.search(r"\b(?:ait|jhall)\b", question, re.IGNORECASE)
                requests[hid] = {**requests[base], "question": template.format(
                    ip=ip.group() if ip else "", account=account.group() if account else "")}
                scheduled.append(hid)
        with TestClient(app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 31000)) as api, (
            output.open("x", encoding="utf-8")
        ) as log:
            for index, cid in enumerate(scheduled):
                arms = ("initial", "supplementary") if index % 2 == 0 else ("supplementary", "initial")
                for arm in arms:
                    started = time.monotonic()
                    calls_before = client.attempts
                    entry = {"case_id": cid, "arm": arm, "attempt": 1}
                    try:
                        response = api.post("/api/v1/graphrag/query",
                                            json={**requests[cid], "experimental": arm})
                        doc = response.json()
                        doc.get("experiment", {}).pop("archive_grants", None)
                        entry.update(http_status=response.status_code, result=doc)
                    except Exception as exc:  # noqa: BLE001
                        # Preserve every scheduled attempt even if the endpoint fails.
                        entry["error"] = type(exc).__name__
                    entry.update(elapsed_ms=round((time.monotonic() - started) * 1000),
                                 provider_attempts=client.attempts - calls_before)
                    print(json.dumps(entry, ensure_ascii=False, default=str), file=log, flush=True)
                    print(cid, arm, entry.get("http_status", "ERROR"), flush=True)
            after = snapshot(runtime, environments, sources)
            print(json.dumps({"snapshot_after": after, "unchanged": before == after,
                              "provider_attempts": client.attempts}), file=log, flush=True)


if __name__ == "__main__":
    main()
