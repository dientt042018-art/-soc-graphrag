"""Gated DeepSeek probes and initial-only Workspace benchmark. No automatic retries."""

import argparse
import hashlib
import json
import time
from contextlib import nullcontext
from dataclasses import asdict
from datetime import UTC, datetime
from types import SimpleNamespace

from fastapi.testclient import TestClient
from soc_graphrag.api.graphrag import (
    WorkspaceQuery,
    build_request,
    runtime_factory,
    service_factory,
)
from soc_graphrag.core.config import PROJECT_ROOT, Settings
from soc_graphrag.core.llm_config import LLMSettings
from soc_graphrag.infrastructure.llm import DeepSeekClient, LLMError
from soc_graphrag.main import create_app
from soc_graphrag.modules.graphrag.query_understanding.understanding import (
    PARAMETERS,
    SPECIFIC,
    Request,
    understand,
)
from soc_graphrag.modules.graphrag.runtime import open_runtime
from soc_graphrag.modules.graphrag.workspace import workspace

DATA = PROJECT_ROOT / "data"


def probe_config(settings):
    return {"model": settings.llm_model, "reasoning": "high", "timeout": settings.llm_timeout_seconds,
            "output_tokens": settings.llm_output_tokens,
            "schema_sha256": hashlib.sha256(json.dumps(SPECIFIC, sort_keys=True).encode()).hexdigest()}


def cost_bounds(usage):
    """Published Flash token rates, USD. Bounds include unknown peak/holiday status."""
    inputs, outputs, cached = (usage.get(k) for k in ("input_tokens", "output_tokens", "cached_input_tokens"))
    if inputs is None or outputs is None or (cached is not None and not 0 <= cached <= inputs):
        return None
    low_cached = inputs if cached is None else cached
    high_cached = 0 if cached is None else cached
    low = (low_cached * .003 + (inputs - low_cached) * .15 + outputs * .6) / 1_000_000
    high = (high_cached * .006 + (inputs - high_cached) * .3 + outputs * 1.2) / 1_000_000
    return {"usd_off_peak_lower": low, "usd_peak_upper": high}


def configured():
    settings = LLMSettings()
    if not settings.deepseek_api_key.get_secret_value().strip() or not Settings().graphrag_allow_cloud:
        raise ValueError("DeepSeek key or cloud authorization configuration unavailable")
    return settings


class ObservedClient(DeepSeekClient):
    def __init__(self, settings):
        super().__init__(settings)
        self.calls = []

    def generate(self, *args, **kwargs):
        started = time.monotonic()
        record = {"utc": datetime.now(UTC).isoformat()}
        try:
            answer = super().generate(*args, **kwargs)
            record["usage"] = asdict(answer.usage)
            record["published_price_estimate"] = cost_bounds(record["usage"])
            return answer
        except LLMError as exc:
            record.update(error=exc.code.value, usage=asdict(exc.usage),
                          diagnostic=asdict(exc.diagnostic) if exc.diagnostic else None)
            record["published_price_estimate"] = cost_bounds(record["usage"])
            raise
        finally:
            record["elapsed_ms"] = round((time.monotonic() - started) * 1000)
            self.calls.append(record)


def check_operations(operations):
    for index, raw in enumerate(operations):
        req = Request.model_validate(raw)
        if req.operation not in PARAMETERS:
            raise ValueError("Unknown operation")
        allowed, required = PARAMETERS[req.operation]
        if req.model_fields_set - {"operation", *allowed} or any(getattr(req, f) is None for f in required):
            raise ValueError("Invalid operation fields")
        if req.seed is not None and not 0 <= req.seed < index:
            raise ValueError("Invalid backward dependency")


def probe():
    client = ObservedClient(configured())
    with (DATA / "deepseek01b-probe.jsonl").open("x", encoding="utf-8") as out:
        ready = True
        questions = (
            "List security alerts in the selected window and correlate them with network flows.",
            "Find DNS events in the selected window, then correlate their matching network flows.",
            "Count HTTP requests in the selected window.",
        )
        authority = SimpleNamespace(start_ms=0, end_ms=1000)
        for index, question in enumerate(questions):
            if index:
                time.sleep(20)
            entry = {"attempt": index + 1}
            try:
                operations, _ = understand(client.generate, question, authority,
                                          {"environment": "synthetic", "sources": [], "scopes": []})
                check_operations(operations)
                names = [op["operation"] for op in operations]
                required = {"aggregate"} if index == 2 else {"search", "correlate"}
                if not required <= set(names):
                    raise ValueError("Synthetic operation selection did not match intent")
                entry["valid"] = True
            except (LLMError, ValueError, TypeError) as exc:
                entry.update(valid=False, error=exc.code.value if isinstance(exc, LLMError) else type(exc).__name__)
                ready = False
            entry["call"] = client.calls[-1]
            print(json.dumps(entry), file=out, flush=True)
            if not ready:
                break
        reasoning_seen = any((c.get("usage") or {}).get("reasoning_tokens", 0) or 0 for c in client.calls)
        print(json.dumps({"ready": ready and reasoning_seen, "reasoning_observed": reasoning_seen,
                          "calls": len(client.calls), "config": probe_config(client.settings)}),
              file=out, flush=True)


def fingerprint(runtime, contexts):
    digest = hashlib.sha256()
    env = sorted({str(c.environment_id) for c in contexts})
    sources = {str(s) for c in contexts for s in (
        (c.selected_source_id,) if c.selected_source_id else c.allowed_source_ids)}
    if any(c.allow_all_sources and not c.selected_source_id for c in contexts):
        sources.update(str(s.id) for e in runtime.catalog.environments if str(e.id) in env for s in e.sources)
    identity, marker, _ = runtime.sync.target.inspect()
    digest.update(json.dumps([identity.id, str(marker)], sort_keys=True).encode())
    count = 0
    with runtime.sync.target.driver.session(database=runtime.sync.target.database, default_access_mode="READ") as session:
        for row in session.run(
            "MATCH (e:Event) WHERE e.environment_id IN $env AND e.source_id IN $src "
            "OPTIONAL MATCH (e)-[r]->(n) RETURN properties(e) AS event, labels(e) AS labels, "
            "type(r) AS role, properties(r) AS edge, properties(n) AS node, labels(n) AS node_labels "
            "ORDER BY e.record_id, r.rel_id", env=env, src=sorted(sources)
        ):
            value = json.dumps(dict(row), sort_keys=True, default=str, ensure_ascii=False).encode()
            digest.update(len(value).to_bytes(8, "big"))
            digest.update(value)
            count += 1
    trusted = [c.model_dump(mode="json") if hasattr(c, "model_dump") else asdict(c) for c in contexts]
    return {"graph_sha256": digest.hexdigest(), "graph_rows": count,
            "context_sha256": context_digest(trusted)}


def context_digest(contexts):
    normalized = [{**c, "capabilities": sorted(c["capabilities"])} for c in contexts]
    return hashlib.sha256(json.dumps(normalized, sort_keys=True, default=str).encode()).hexdigest()


def historical_context_digest():
    rows = [json.loads(line) for line in (DATA / "redesign07-ab.jsonl").read_text(encoding="utf-8").splitlines()]
    by_id = {r["case_id"]: r["result"]["context"] for r in rows if r.get("arm") == "initial"}
    return context_digest([by_id[f"U{i:02}"] for i in range(1, 51)])


def run(*, resume=False):
    receipts = [json.loads(line) for line in (DATA / "deepseek01b-probe.jsonl").read_text(encoding="utf-8").splitlines()]
    if not receipts or receipts[-1].get("ready") is not True:
        raise ValueError("DeepSeek readiness has not passed")
    settings_llm = configured()
    if receipts[-1].get("config") != probe_config(settings_llm):
        raise ValueError("Provider configuration changed since readiness")
    client = ObservedClient(settings_llm)
    settings = Settings()
    old_hashes = json.loads((DATA / "quality01-input-hashes.json").read_text(encoding="utf-8"))
    corpus = DATA / "simp01b/adjudication.json"
    if hashlib.sha256(corpus.read_bytes()).hexdigest() != old_hashes["data/simp01b/adjudication.json"]:
        raise ValueError("Benchmark corpus changed since the Gemini checkpoint")
    cases = {r["case_id"]: r["workspace_request"] for r in json.loads(
        (DATA / "simp01b/adjudication.json").read_text(encoding="utf-8-sig"))}
    ids = [f"U{i:02}" for i in range(1, 51)]
    plan = (PROJECT_ROOT / settings.graphrag_replay_plan).resolve() if settings.graphrag_replay_plan else None
    dataset = (PROJECT_ROOT / settings.graphrag_replay_dataset).resolve() if settings.graphrag_replay_dataset else None
    with open_runtime(settings=settings, replay_plan=plan, replay_dataset=dataset) as runtime:
        contexts = [runtime.catalog.resolve(build_request(WorkspaceQuery.model_validate(
            {**cases[cid], "cloud_approved": True}), runtime.catalog)) for cid in ids]
        before = fingerprint(runtime, contexts)
        prior = json.loads((DATA / "quality01-checkpoint.json").read_text(encoding="utf-8"))
        if (before["graph_sha256"] != prior["graph"]["sha256"]
                or before["context_sha256"] != historical_context_digest()):
            raise ValueError("Graph or trusted context differs from the QUALITY.01 checkpoint")
        completed = []
        output_name = "deepseek01b-baseline.jsonl"
        if resume:
            paths = [DATA / "deepseek01b-baseline.jsonl", DATA / "deepseek01b-baseline-continuation.jsonl"]
            paths += sorted(DATA.glob("deepseek01b-baseline-part*.jsonl"))
            for path in paths:
                if not path.exists():
                    continue
                saved = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
                completed.extend(row["case_id"] for row in saved if "case_id" in row)
                if (completed != ids[:len(completed)] or saved[0].get("snapshot_before") != before
                        or saved[-1].get("snapshot_after") != before
                        or saved[0].get("model") != client.settings.llm_model):
                    raise ValueError("Cannot resume: prior attempts or snapshot do not match")
            if not completed or len(completed) == len(ids):
                raise ValueError("No resumable attempts")
            output_name = f"deepseek01b-baseline-part{len(paths):02}.jsonl"
        app = create_app(settings)
        app.state.infrastructure = type("LocalInfrastructure", (), {"sqlite": None})()
        app.dependency_overrides[runtime_factory] = lambda: lambda **_: nullcontext(runtime)
        app.dependency_overrides[service_factory] = lambda: (
            lambda rt: lambda request, **kw: workspace(rt, request, client=client, **kw)
        )
        with TestClient(app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 31000)) as api, (
            DATA / output_name
        ).open("x", encoding="utf-8") as out:
            print(json.dumps({"snapshot_before": before, "model": client.settings.llm_model}), file=out, flush=True)
            attempted = 0
            for cid in ids[len(completed):]:
                if attempted:
                    time.sleep(20)
                started = time.monotonic()
                offset = len(client.calls)
                entry = {"case_id": cid, "attempt": 1}
                try:
                    response = api.post("/api/v1/graphrag/query", json={
                        **cases[cid], "cloud_approved": True, "experimental": "initial"})
                    doc = response.json()
                    (doc.get("experiment") or {}).pop("archive_grants", None)
                    entry.update(http_status=response.status_code, result=doc)
                except Exception as exc:  # noqa: BLE001
                    entry["local_error"] = type(exc).__name__
                calls = client.calls[offset:]
                entry.update(calls=calls, elapsed_ms=round((time.monotonic() - started) * 1000))
                print(json.dumps(entry, ensure_ascii=False, default=str), file=out, flush=True)
                attempted += 1
                if (len(calls) != 1 or any(c.get("error") not in (None, "TIMEOUT", "INCOMPLETE") for c in calls)
                        or entry.get("http_status") != 200 or "local_error" in entry):
                    break
            print(json.dumps({"attempted": attempted, "previous_attempts": len(completed),
                              "unattempted": ids[len(completed) + attempted:],
                              "snapshot_after": fingerprint(runtime, contexts), "calls": len(client.calls)}),
                  file=out, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--confirm-probe", action="store_true")
    group.add_argument("--confirm-baseline", action="store_true")
    parser.add_argument("--resume", action="store_true", help="Continue unattempted cases without replaying prior attempts")
    args = parser.parse_args()
    if args.resume and not args.confirm_baseline:
        parser.error("--resume requires --confirm-baseline")
    probe() if args.confirm_probe else run(resume=args.resume)
