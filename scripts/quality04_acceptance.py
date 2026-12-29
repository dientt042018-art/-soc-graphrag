"""Replay existing fixtures through public Workspace or serve a scripted browser session."""
import argparse
import json
from contextlib import nullcontext
from functools import partial
from types import SimpleNamespace

import uvicorn

import deepseek_quality01b as base
from quality03b_frozen_responses import traces
from soc_graphrag.infrastructure.llm import ErrorCode, LLMError, StructuredResponse


def main(serve):
    settings = base.Settings(graphrag_allow_cloud=True)
    data = base.DATA
    corpus = json.loads((data / "simp01b/adjudication.json").read_text(encoding="utf-8-sig"))
    fixtures = {r["case_id"]: r["workspace_request"] for r in corpus}
    registered = json.loads((data / "quality02d-preregistered.json").read_text(encoding="utf-8"))
    fixtures.update(registered["panel"])
    cases = {r["case_id"]: r["result"]["experiment"]["operations"]
             for r in traces("quality02d-panel-attempts.jsonl")
             if r.get("arm") == "P1" and r.get("case_id") in ("U02", "U15", "U28")}
    cases.update({r["case_id"]: r["result"]["experiment"]["operations"]
                  for r in traces("quality02d-targeted-attempts.jsonl") if "case_id" in r})
    lab = json.loads((data / "quality02b-expressiveness.json").read_text(encoding="utf-8"))
    cases["U43"] = lab["scripted"]["pagination"]["result"]["experiment"]["operations"]
    ids_by_question = {fixtures[cid]["question"]: cid for cid in cases}
    usage = []

    class Scripted:
        def __init__(self, cid, fail=False):
            self.cid = cid
            self.fail = fail

        def generate(self, _system, text, schema):
            body = json.loads(text)
            if "requests" in schema["properties"]:
                usage.append((self.cid, "QU"))
                assert body["question"] == fixtures[self.cid]["question"]
                return StructuredResponse(json.dumps({"requests": cases[self.cid]}))
            usage.append((self.cid, "synthesis"))
            if self.fail:
                raise LLMError(ErrorCode.API_FAILURE)
            code = next(code for code, value in body["sample"].items() if value["kind"] == "physical_path")
            return StructuredResponse(json.dumps({"observations": [{
                "kind": "observation", "text": "Đường dẫn thể hiện liên kết SOURCE_IP trong phạm vi quan sát.",
                "citations": [code],
            }]}))

    plan = base.PROJECT_ROOT / settings.graphrag_replay_plan if settings.graphrag_replay_plan else None
    dataset = base.PROJECT_ROOT / settings.graphrag_replay_dataset if settings.graphrag_replay_dataset else None
    with base.open_runtime(settings=settings, replay_plan=plan, replay_dataset=dataset) as runtime:
        contexts = [runtime.catalog.resolve(base.build_request(base.WorkspaceQuery.model_validate(
            row["workspace_request"]), runtime.catalog)) for row in sorted(corpus, key=lambda row: row["case_id"])]
        before = base.fingerprint(runtime, contexts)
        assert before == registered["snapshot"]
        app = base.create_app(settings)
        app.state.infrastructure = SimpleNamespace(sqlite=None)
        app.dependency_overrides[base.runtime_factory] = lambda: lambda **_: nullcontext(runtime)

        def scripted_workspace(rt, request, **kwargs):
            cid = ids_by_question.get(request.question)
            if cid is None:
                from fastapi import HTTPException
                raise HTTPException(422, "QUESTION_NOT_IN_ACCEPTANCE_FIXTURES")
            doc = base.workspace(rt, request, client=Scripted(cid), **kwargs)
            assert doc["response"]["generation"]["llm_status"] == "NOT_RUN"
            return doc

        app.dependency_overrides[base.service_factory] = lambda: lambda rt: partial(scripted_workspace, rt)
        if serve:
            uvicorn.run(app, host="127.0.0.1", port=8094, lifespan="off", access_log=False)
            return

        responses, archive = {}, {}
        with base.TestClient(app, base_url="http://127.0.0.1:8094", client=("127.0.0.1", 31000)) as api:
            context = api.get("/api/v1/graphrag/context")
            context.raise_for_status()
            assert context.json()["target_id"] == str(runtime.catalog.target_id)
            for cid in cases:
                body = {**fixtures[cid], "cloud_approved": True, "experimental": "initial"}
                result = api.post("/api/v1/graphrag/query", json=body)
                result.raise_for_status()
                doc = result.json()
                assert doc["status"] == ("PARTIAL" if cid == "U43" else "COMPLETE"), cid
                assert doc["experiment"]["operations"] == cases[cid]
                references = {(r["reference"]["stage"], r["reference"]["kind"], r["reference"]["key"])
                              for r in doc["evidence"]}
                assert all(tuple(c["reference"][k] for k in ("stage", "kind", "key")) in references
                           for c in doc["response"]["citations"])
                grants = doc["experiment"].pop("archive_grants")
                if cid in ("U02", "U43"):
                    ref = next(c["reference"] for c in doc["response"]["citations"] if c["reference"]["kind"] == "events")
                    record = ref["key"]
                    token = grants[record]
                    endpoint = "/api/v1/graphrag/experimental/archive"
                    data_body = {"record_id": record, "token": token, "operation": "GetEvent"}
                    authorized = api.post(endpoint, json=data_body)
                    denied = api.post(endpoint, json={**data_body, "token": token + "0"})
                    archive[cid] = {"authorized_status": authorized.status_code, "tampered_status": denied.status_code,
                                    "authorized_error": authorized.json().get("detail") if authorized.is_error else None}
                    assert denied.status_code == 403
                    if cid == "U02":
                        assert authorized.status_code == 200, archive[cid]
                responses[cid] = doc
            blocked = api.post("/api/v1/graphrag/query", json={**fixtures["U02"], "cloud_approved": False})
            rejected = api.post("/api/v1/graphrag/query", json={**fixtures["U02"], "cloud_approved": True},
                                headers={"origin": "https://example.invalid"})
            assert blocked.status_code == rejected.status_code == 403

        assert len(usage) == len(cases) and all(stage == "QU" for _, stage in usage)
        page = responses["U43"]["response"]
        assert page["coverage"][0]["next_offset"] == 50 and page["coverage"][1]["exact_count"] == 72
        assert sum(len(o.get("matches", [])) for s in responses["H01"]["experiment"]["sections"]
                   for o in s["outputs"]) == 3
        assert responses["U28"]["graph"]["entities"] and responses["H02"]["graph"]["relationships"]
        request = base.build_request(base.WorkspaceQuery.model_validate(fixtures["H02"]), runtime.catalog)
        synthesis = {}
        for fail in (False, True):
            doc = base.workspace(runtime, request, analyze=True, client=Scripted("H02", fail))
            generation = doc["response"]["generation"]
            assert generation["llm_status"] == ("FALLBACK" if fail else "COMPLETE"), generation
            assert (doc["response"]["answer"] == responses["H02"]["response"]["answer"]) == fail
            assert doc["response"]["citations"] == responses["H02"]["response"]["citations"]
            assert doc["response"]["coverage"] == responses["H02"]["response"]["coverage"]
            synthesis[generation["llm_status"]] = {"answer": doc["response"]["answer"], "generation": generation}
        assert base.fingerprint(runtime, contexts) == before
        (data / "quality04-workspace-acceptance.json").write_text(json.dumps({
            "snapshot": before, "responses": responses, "archive": archive, "synthesis": synthesis,
            "boundary": {"no_cloud_approval": 403, "foreign_origin": 403}, "scripted_calls": usage,
        }, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"{len(responses)} Workspace cases, archive and 2 internal synthesis cases verified")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--serve", action="store_true")
    main(parser.parse_args().serve)
