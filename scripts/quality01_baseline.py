"""Checkpoint, probe and gated initial-only Workspace baseline for QUALITY.01."""

import argparse
import hashlib
import json
import re
import time
from contextlib import nullcontext
from dataclasses import asdict

import httpx
from fastapi.testclient import TestClient
from redesign07_benchmark import snapshot
from soc_graphrag.api.graphrag import (
    WorkspaceQuery,
    build_request,
    runtime_factory,
    service_factory,
)
from soc_graphrag.core.config import PROJECT_ROOT, Settings
from soc_graphrag.core.llm_config import LLMSettings
from soc_graphrag.infrastructure.llm import GeminiClient, LLMError
from soc_graphrag.main import create_app
from soc_graphrag.modules.graphrag.runtime import open_runtime
from soc_graphrag.modules.graphrag.workspace import workspace

DATA = PROJECT_ROOT / "data"
MODEL = "gemini-3.5-flash-lite"
PREFIX = "quality01"


def artifact(name):
    return DATA / f"{PREFIX}-{name}"


def safe_value(value):
    return value if isinstance(value, str) and re.fullmatch(r"[a-zA-Z0-9_./:+ -]{1,160}", value) else None


class MetadataTransport(httpx.BaseTransport):
    def __init__(self):
        self.inner = httpx.HTTPTransport(retries=0, trust_env=False)
        self.records = []

    def handle_request(self, request):
        response = self.inner.handle_request(request)
        item = {"http_status": response.status_code}
        for key in ("retry-after", "x-ratelimit-limit", "x-ratelimit-remaining",
                    "x-ratelimit-reset", "x-ratelimit-limit-requests", "x-ratelimit-remaining-requests"):
            if key in response.headers:
                item[key] = safe_value(response.headers[key])
        if response.status_code >= 400:
            try:
                body = json.loads(response.read())
                error = body.get("error", {})
                if isinstance(error, dict):
                    item["provider_status"] = safe_value(error.get("status"))
                    details = []
                    for detail in error.get("details", []):
                        if not isinstance(detail, dict):
                            continue
                        kind = str(detail.get("@type", "")).rsplit("/", 1)[-1]
                        if kind == "google.rpc.RetryInfo":
                            details.append({"type": kind, "retryDelay": safe_value(detail.get("retryDelay"))})
                        elif kind == "google.rpc.QuotaFailure":
                            violations = []
                            for violation in detail.get("violations", []):
                                if isinstance(violation, dict):
                                    violations.append({k: safe_value(str(violation[k])) for k in
                                                       ("quotaMetric", "quotaId", "quotaValue")
                                                       if k in violation})
                            details.append({"type": kind, "violations": violations})
                    if details:
                        item["details"] = details
            except (ValueError, TypeError, AttributeError):
                item["metadata_parse"] = "UNAVAILABLE"
        self.records.append(item)
        return response

    def close(self):
        self.inner.close()


class ObservedClient(GeminiClient):
    def __init__(self, settings):
        super().__init__(settings)
        self.settings = settings
        self.calls = []

    def generate(self, *args, **kwargs):
        transport = MetadataTransport()
        client = GeminiClient(self.settings, transport=transport)
        record = {}
        started = time.monotonic()
        try:
            answer = client.generate(*args, **kwargs)
            record["usage"] = asdict(answer.usage)
            return answer
        except LLMError as exc:
            record.update(error=exc.code.value, diagnostic=asdict(exc.diagnostic) if exc.diagnostic else None,
                          usage=asdict(exc.usage))
            raise
        except Exception as exc:
            record.update(error="LOCAL_RUNTIME", exception=type(exc).__name__)
            raise
        finally:
            transport.close()
            record.update(elapsed_ms=round((time.monotonic() - started) * 1000), http=transport.records)
            self.calls.append(record)


def config():
    llm = LLMSettings()
    if llm.llm_model != MODEL or not llm.gemini_api_key.get_secret_value().strip():
        raise ValueError("Approved Gemini model or credentials unavailable")
    return llm


def checkpoint():
    llm = config()
    digest = hashlib.sha256()
    root = PROJECT_ROOT / "backend/src/soc_graphrag/modules/graphrag"
    for path in sorted(root.rglob("*.py")):
        digest.update(path.relative_to(root).as_posix().encode())
        digest.update(path.read_bytes())
    cases = json.loads((DATA / "simp01b/adjudication.json").read_text(encoding="utf-8-sig"))
    requests = [c["workspace_request"] for c in cases]
    settings = Settings()
    plan = (PROJECT_ROOT / settings.graphrag_replay_plan).resolve() if settings.graphrag_replay_plan else None
    dataset = (PROJECT_ROOT / settings.graphrag_replay_dataset).resolve() if settings.graphrag_replay_dataset else None
    with open_runtime(settings=settings, replay_plan=plan, replay_dataset=dataset) as runtime:
        contexts = [runtime.catalog.resolve(build_request(WorkspaceQuery.model_validate(
            {**request, "cloud_approved": True}), runtime.catalog)) for request in requests]
        environments = {str(c.environment_id) for c in contexts}
        sources = {str(s) for c in contexts for s in (
            (c.selected_source_id,) if c.selected_source_id else c.allowed_source_ids)}
        if any(c.allow_all_sources and not c.selected_source_id for c in contexts):
            sources.update(str(s.id) for e in runtime.catalog.environments
                           if str(e.id) in environments for s in e.sources)
        graph = snapshot(runtime, environments, sources)
        trusted = [c.model_dump(mode="json") if hasattr(c, "model_dump") else asdict(c) for c in contexts]
    return {"model": llm.llm_model, "provider": llm.llm_provider, "api_version": llm.llm_api_version,
            "timeout_seconds": llm.llm_timeout_seconds, "input_bytes": llm.llm_input_bytes,
            "output_tokens": llm.llm_output_tokens, "cloud_allowed": settings.graphrag_allow_cloud,
            "runtime_sha256": digest.hexdigest(), "graph": graph,
            "trusted_context_sha256": hashlib.sha256(json.dumps(trusted, sort_keys=True, default=str).encode()).hexdigest()}


def probe():
    if artifact("provider.json").exists():
        raise ValueError("Probe receipt already exists; do not repeat without fresh approval")
    if not Settings().graphrag_allow_cloud:
        raise ValueError("Cloud disabled")
    client = ObservedClient(config())
    schema = {"type": "object", "properties": {"ok": {"type": "boolean"}}, "required": ["ok"]}
    results = []
    for index in range(2):
        if index:
            time.sleep(30)
        try:
            response = client.generate("Return a JSON object with ok=true.", "Synthetic readiness check.", schema)
            valid = json.loads(response.text).get("ok") is True
            results.append({"attempt": index + 1, "valid": valid, **client.calls[-1]})
            if not valid:
                break
        except (LLMError, ValueError, AttributeError):
            results.append({"attempt": index + 1, "valid": False, **client.calls[-1]})
            break
    report = {"ready": len(results) == 2 and all(r["valid"] for r in results), "attempts": results}
    with artifact("provider.json").open("x", encoding="utf-8") as out:
        json.dump(report, out, indent=2)
    print(json.dumps(report, indent=2))


def baseline():
    readiness = json.loads(artifact("provider.json").read_text(encoding="utf-8"))
    if not readiness["ready"]:
        raise ValueError("Provider readiness failed; baseline not started")
    expected = json.loads(artifact("checkpoint.json").read_text(encoding="utf-8"))
    current = checkpoint()
    if current != {k: v for k, v in expected.items() if k not in ("commit", "branch")}:
        raise ValueError("Checkpoint changed")
    settings = Settings()
    if not settings.graphrag_allow_cloud:
        raise ValueError("Cloud disabled")
    client = ObservedClient(config())
    cases = {c["case_id"]: c["workspace_request"] for c in json.loads(
        (DATA / "simp01b/adjudication.json").read_text(encoding="utf-8-sig"))}
    plan = (PROJECT_ROOT / settings.graphrag_replay_plan).resolve() if settings.graphrag_replay_plan else None
    dataset = (PROJECT_ROOT / settings.graphrag_replay_dataset).resolve() if settings.graphrag_replay_dataset else None
    with open_runtime(settings=settings, replay_plan=plan, replay_dataset=dataset) as runtime:
        app = create_app(settings)
        app.state.infrastructure = type("LocalInfrastructure", (), {"sqlite": None})()
        app.dependency_overrides[runtime_factory] = lambda: lambda **_: nullcontext(runtime)
        app.dependency_overrides[service_factory] = lambda: (
            lambda rt: lambda request, **kw: workspace(rt, request, client=client, **kw))
        with TestClient(app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 31000)) as api, (
            artifact("baseline.jsonl")
        ).open("x", encoding="utf-8") as out:
            completed = 0
            for index in range(1, 51):
                if index > 1:
                    time.sleep(60)
                cid = f"U{index:02}"
                started = time.monotonic()
                before = len(client.calls)
                entry = {"case_id": cid, "attempt": 1}
                try:
                    response = api.post("/api/v1/graphrag/query", json={
                        **cases[cid], "cloud_approved": True, "experimental": "initial"})
                    doc = response.json()
                    (doc.get("experiment") or {}).pop("archive_grants", None)
                    entry.update(http_status=response.status_code, result=doc)
                except Exception as exc:  # noqa: BLE001
                    entry.update(local_error=type(exc).__name__)
                entry.update(provider_calls=client.calls[before:],
                             elapsed_ms=round((time.monotonic() - started) * 1000))
                print(json.dumps(entry, ensure_ascii=False, default=str), file=out, flush=True)
                completed += 1
                if (any("error" in call for call in entry["provider_calls"]) or "local_error" in entry
                        or entry.get("http_status") != 200 or not entry["provider_calls"]):
                    break
            print(json.dumps({"scheduled": 50, "attempted": completed,
                              "unattempted": [f"U{i:02}" for i in range(completed + 1, 51)]}),
                  file=out, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-id", help="Distinct local receipt name for a separately approved run")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--checkpoint", action="store_true")
    group.add_argument("--confirm-probe", action="store_true")
    group.add_argument("--confirm-baseline", action="store_true")
    args = parser.parse_args()
    if args.run_id:
        if not re.fullmatch(r"[a-zA-Z0-9_-]{1,32}", args.run_id):
            parser.error("Invalid run ID")
        PREFIX = f"quality01-{args.run_id}"
    if args.checkpoint:
        import subprocess

        report = checkpoint()
        report["commit"] = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
        report["branch"] = subprocess.check_output(["git", "branch", "--show-current"], text=True).strip()
        with artifact("checkpoint.json").open("x", encoding="utf-8") as out:
            json.dump(report, out, indent=2)
        print(json.dumps(report, indent=2))
    elif args.confirm_probe:
        probe()
    else:
        baseline()
