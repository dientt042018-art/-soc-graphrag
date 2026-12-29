"""Explicitly gated QUALITY.01C harness with the production QU and reader."""
import argparse
import hashlib
import json
import time
from contextlib import nullcontext
from functools import partial
from unittest.mock import patch

import httpx

import deepseek_quality01b as baseline
from soc_graphrag.infrastructure import llm
from soc_graphrag.modules.graphrag import service


ARMS = {"A": (3072, 30), "B": (8192, 30), "C": (3072, 90),
        "D": (8192, 90), "E": (8192, 90), "F": (8192, 90)}
PANEL = "U02 U04 U10 U15 U19 U26 U28 U32 U37 U40 U41 U49".split()


class ObservedClient(baseline.ObservedClient):
    def __init__(self, settings, arm, *, transport=None):
        output, timeout = ARMS[arm]
        super().__init__(settings.model_copy(update={"llm_output_tokens": output, "llm_timeout_seconds": timeout}))
        self.arm = arm
        self.transport = transport

    def generate(self, *args, **kwargs):
        metadata = {}
        transport = self.transport or httpx.HTTPTransport(trust_env=False)
        arm = self.arm

        class WireTransport(httpx.BaseTransport):
            def handle_request(self, request):
                metadata["http_timeouts"] = request.extensions.get("timeout")
                if arm not in ("E", "F"):
                    return transport.handle_request(request)
                body = json.loads(request.content)
                if arm == "E":
                    body["reasoning"]["effort"] = "low"
                else:
                    body.pop("reasoning")
                    body["thinking"] = {"type": "disabled"}
                headers = request.headers.copy()
                del headers["content-length"]
                return transport.handle_request(httpx.Request(
                    request.method, request.url, json=body, headers=headers, extensions=request.extensions))

            def close(self):
                transport.close()

        http_client = httpx.Client(trust_env=False, transport=WireTransport())

        def after(response):
            if response.is_success:
                response.read()
                try:
                    body = response.json()
                except ValueError:
                    return
                if not isinstance(body, dict):
                    return
                status = body.get("status")
                details = body.get("incomplete_details")
                reason = details.get("reason") if isinstance(details, dict) else None
                metadata["response_status"] = status if status in ("completed", "incomplete", "failed") else None
                metadata["incomplete_reason"] = reason if reason in ("max_output_tokens", "content_filter") else (
                    "unrecognized" if reason is not None else None)

        http_client.event_hooks = {"response": [after]}
        # The replacement is local to this single-threaded benchmark call.
        real_openai = llm.OpenAI

        def sdk(**options):
            return real_openai(**{**options, "http_client": http_client})

        try:
            with http_client, patch.object(llm, "OpenAI", sdk):
                return super().generate(*args, **kwargs)
        finally:
            self.calls[-1].update(metadata, reader_remaining_seconds=kwargs.get("timeout_seconds"))


def probes():
    settings = baseline.configured()
    with (baseline.DATA / "quality01c-probes.jsonl").open("x", encoding="utf-8") as out:
        for index, arm in enumerate(("D", "E", "F")):
            if index:
                time.sleep(20)
            client = ObservedClient(settings, arm)
            try:
                answer = client.generate("Select a read-only operation for this synthetic question.",
                                         "Count synthetic alert records.", baseline.SPECIFIC)
                ops = json.loads(answer.text)["requests"]
                baseline.check_operations(ops)
                valid = bool(ops) and any(op["operation"] == "aggregate" for op in ops)
                if arm == "F":
                    valid = valid and answer.usage.reasoning_tokens == 0
            except (llm.LLMError, ValueError, KeyError, TypeError):
                valid = False
            print(json.dumps({"arm": arm, "valid": valid, **client.calls[-1]}), file=out, flush=True)
            if not valid and (arm == "D" or client.calls[-1].get("error") in ("AUTHENTICATION", "RATE_LIMIT")):
                break


def panel():
    settings = baseline.Settings()
    llm_settings = baseline.configured()
    data = baseline.DATA
    corpus = data / "simp01b/adjudication.json"
    hashes = json.loads((data / "quality01-input-hashes.json").read_text(encoding="utf-8"))
    assert hashlib.sha256(corpus.read_bytes()).hexdigest() == hashes["data/simp01b/adjudication.json"]
    cases = {r["case_id"]: r["workspace_request"] for r in json.loads(corpus.read_text(encoding="utf-8-sig"))}
    receipts = {r["arm"]: r for line in (data / "quality01c-probes.jsonl").read_text(encoding="utf-8").splitlines()
                if (r := json.loads(line))}
    if not receipts.get("D", {}).get("valid"):
        raise ValueError("High/8192 probe has not passed")
    arms = [arm for arm in ARMS if arm not in ("E", "F") or receipts.get(arm, {}).get("valid")]
    plan = baseline.PROJECT_ROOT / settings.graphrag_replay_plan if settings.graphrag_replay_plan else None
    dataset = baseline.PROJECT_ROOT / settings.graphrag_replay_dataset if settings.graphrag_replay_dataset else None
    checkpoint = json.loads((data / "quality01-checkpoint.json").read_text(encoding="utf-8"))
    with baseline.open_runtime(settings=settings, replay_plan=plan, replay_dataset=dataset) as runtime:
        contexts = [runtime.catalog.resolve(baseline.build_request(
            baseline.WorkspaceQuery.model_validate({**cases[cid], "cloud_approved": True}), runtime.catalog))
            for cid in sorted(cases)]
        before = baseline.fingerprint(runtime, contexts)
        if (before["graph_sha256"] != checkpoint["graph"]["sha256"]
                or before["context_sha256"] != baseline.historical_context_digest()):
            raise ValueError("Checkpoint mismatch")
        app = baseline.create_app(settings)
        app.state.infrastructure = type("LocalInfrastructure", (), {"sqlite": None})()
        app.dependency_overrides[baseline.runtime_factory] = lambda: lambda **_: nullcontext(runtime)
        with baseline.TestClient(app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 31000)) as api, (
            data / "quality01c-attempts.jsonl"
        ).open("x", encoding="utf-8") as out:
            print(json.dumps({"snapshot_before": before, "arms": arms, "panel": PANEL}), file=out, flush=True)
            for index, cid in enumerate(PANEL):
                for arm in arms[index % len(arms):] + arms[:index % len(arms)]:
                    client = ObservedClient(llm_settings, arm)
                    app.dependency_overrides[baseline.service_factory] = lambda: (
                        lambda rt: partial(baseline.workspace, rt, client=client))
                    started = time.monotonic()
                    row = {"arm": arm, "case_id": cid, "attempt": 1}
                    try:
                        with patch.object(service, "Retrieval", partial(service.Retrieval, seconds=120)):
                            response = api.post("/api/v1/graphrag/query", json={
                                **cases[cid], "cloud_approved": True, "experimental": "initial"})
                        result = response.json()
                        (result.get("experiment") or {}).pop("archive_grants", None)
                        row.update(http_status=response.status_code, result=result)
                    except Exception as exc:
                        row["local_error"] = type(exc).__name__
                    row.update(calls=client.calls, elapsed_ms=round((time.monotonic() - started) * 1000))
                    print(json.dumps(row, ensure_ascii=False), file=out, flush=True)
                    if row.get("http_status") != 200 or len(client.calls) != 1:
                        return
                    if any(c.get("error") in ("RATE_LIMIT", "AUTHENTICATION") for c in client.calls):
                        return
                    time.sleep(5)
            print(json.dumps({"snapshot_after": baseline.fingerprint(runtime, contexts)}), file=out, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--confirm-probes", action="store_true")
    group.add_argument("--confirm-panel", action="store_true")
    args = parser.parse_args()
    (probes if args.confirm_probes else panel)()
