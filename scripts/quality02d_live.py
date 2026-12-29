"""One-shot QUALITY.02D validation. Explicit opt-in and no retries."""
import argparse
import hashlib
import json
import time
from contextlib import nullcontext
from functools import partial
from unittest.mock import patch

import deepseek_quality01b as base
from quality01c_inference import ObservedClient
from quality02a_expressiveness import EDGE, EVENT, authority_for
from soc_graphrag.modules.graphrag import service
from soc_graphrag.modules.graphrag.query_understanding import understanding as qu


HASHES = {
    "P0": "afe948745b1c332bbea78a8762a4cec5169ce117d94258d5be94bda9f32ef9df",
    "P1": "caa3e1e455eb8f284f5eaf7f185620bbde9360f171013e769847d58470c25f94",
    "schema": "e05a1ef8a5f44e21ea9994bb8b92335cbe16224407a1eaafb221db13d9e1c7e0",
}
CORRECTED_SCHEMA = "9912e0687d0e64ecc57f123ee32d5f9d9fc5fc223792f1759ccbd6c1a1d55e67"
TARGETED_HASHES = {
    "candidate": "789fef49850b0925762d714071522d50b670ffec527983e724ec0ac7f755beb8",
    "schema": "496e65134341768a291d7c69062cd71f5ae86ac9b722d5f2ace0c7c2af91ddb1",
}
PANEL = ("U26", "U28", "U15", "U02", "H01", "H02")
HELD = {
    "H01": ("U26", "For successful SSH sign-ins in the current selection, find the canonical Linux Audit "
             "candidate pairs. Inspect the matching Audit records, then count distinct candidate pairs. "
             "Treat the pairs as observation candidates."),
    "H02": ("U15", "Starting with the network alerts in the current selection, follow each alert's source-IP "
             "relationship to its scoped IP identity. List the flows linked to those same identities by a "
             "source-IP relationship and count distinct scoped IP identities on the alert paths."),
}


def digest(value):
    return hashlib.sha256(value).hexdigest()


def write_record(stream, value):
    print(json.dumps(value, ensure_ascii=False, default=str), file=stream, flush=True)


def main(live, targeted=False):
    data = base.DATA
    p1 = (data / "quality02c-p1-final.txt").read_bytes()
    schema = json.dumps(qu.SPECIFIC, sort_keys=True, separators=(",", ":")).encode()
    candidate = (data / "quality02d-seed-endpoint-candidate.txt").read_bytes() if targeted else b""
    expected = TARGETED_HASHES if targeted else {**HASHES, "schema": CORRECTED_SCHEMA}
    actual = ({"candidate": digest(candidate), "schema": digest(schema)} if targeted else
              {"P0": digest(qu.SYSTEM.encode()), "P1": digest(p1), "schema": digest(schema)})
    if actual != expected:
        raise ValueError("Prompt or schema fingerprint mismatch")
    rendered = (data / "quality02c-p1-rendered.txt").read_bytes()
    parity = json.loads((data / "quality02c-grounding.json").read_text(encoding="utf-8"))
    if not targeted and (rendered != p1 or not all(parity["checks"].values()) or len(parity["prompt_parity"]) != 37
                         or parity.get("canonical_schema_sha256") != CORRECTED_SCHEMA):
        raise ValueError("Final prompt parity is missing or failed")
    prompts = {"candidate": candidate.decode()} if targeted else {"P0": qu.SYSTEM, "P1": p1.decode()}
    settings = base.Settings()
    corpus = data / "simp01b/adjudication.json"
    fixture = {row["case_id"]: row["workspace_request"]
               for row in json.loads(corpus.read_text(encoding="utf-8-sig"))}
    cases = {cid: fixture[cid] for cid in PANEL if cid in fixture}
    cases.update({cid: {**fixture[source], "question": question} for cid, (source, question) in HELD.items()})
    plan = base.PROJECT_ROOT / settings.graphrag_replay_plan if settings.graphrag_replay_plan else None
    dataset = base.PROJECT_ROOT / settings.graphrag_replay_dataset if settings.graphrag_replay_dataset else None
    with base.open_runtime(settings=settings, replay_plan=plan, replay_dataset=dataset) as runtime:
        contexts = [runtime.catalog.resolve(base.build_request(base.WorkspaceQuery.model_validate(
            {**fixture[cid], "cloud_approved": True}), runtime.catalog)) for cid in sorted(fixture)]
        snapshot = base.fingerprint(runtime, contexts)
        stage = json.loads((data / "quality02b-expressiveness.json").read_text(encoding="utf-8"))
        if snapshot != stage["snapshot"] or snapshot["context_sha256"] != base.historical_context_digest():
            raise ValueError("Snapshot or authority mismatch")
        lookup = {}

        def oracle(cid, label, query, **params):
            authority = authority_for(runtime, base.build_request(
                base.WorkspaceQuery.model_validate(cases[cid]), runtime.catalog))
            target = runtime.sync.target
            with target.driver.session(database=target.database, default_access_mode="READ") as session:
                rows = [dict(row) for row in session.run(
                    query, env=authority.environment, sources=list(authority.sources),
                    scopes=list(authority.scopes), start=authority.start_ms, end=authority.end_ms, **params)]
            lookup.setdefault(cid, {})[label] = {"cypher": query, "params": params, "rows": rows}

        lab = stage["scripted"]
        ip = lab["event_and_relationship"]["result"]["experiment"]["operations"][0]["ip"]
        account = lab["audit_correlation"]["result"]["experiment"]["operations"][0]["account"]
        for cid in ("U26", "H01"):
            clause = stage["queries"]["audit_pairs"]
            if cid == "H01":
                clause = clause.replace(" AND e.account_label=$account", "")
            oracle(cid, "pairs", clause, account=account)
        oracle("U28", "identities", EDGE + """
AND type(r)='HAS_ACCOUNT' AND n.entity_type='Account' AND n.identity_value=$name
RETURN DISTINCT n.entity_id AS id ORDER BY id""", name="ait")
        query = stage["queries"]["event_filter"]
        oracle("U02", "events", query, ip=ip)
        oracle("U15", "paths", stage["queries"]["source_paths"], ip=ip)
        oracle("H02", "paths", EDGE + """
AND type(r)='SOURCE_IP' AND e.source_event_type='alert'
MATCH (f:Event)-[s:SOURCE_IP]->(n)
WHERE f.source_event_type='flow' AND """ + EVENT.replace("e.", "f.") + """
RETURN DISTINCT e.record_id AS alert,n.entity_id AS entity,r.rel_id AS alert_edge,
f.record_id AS flow,s.rel_id AS flow_edge ORDER BY alert,flow""")
        if any(not group["rows"] for entries in lookup.values() for group in entries.values()):
            raise ValueError("Oracle returned no evidence for a registered case")
        prereg = {"hashes": HASHES, "snapshot": snapshot, "panel": cases, "oracle": lookup,
                  "order": [[cid, arm] for i, cid in enumerate(PANEL)
                            for arm in (("P0", "P1") if i % 2 == 0 else ("P1", "P0"))]}
        registered = data / "quality02d-preregistered.json"
        if not live:
            with registered.open("x", encoding="utf-8") as stream:
                write_record(stream, prereg)
            return
        if json.loads(registered.read_text(encoding="utf-8")) != prereg:
            raise ValueError("Preregistered experiment does not match current data")

        llm_settings = base.configured()
        app = base.create_app(settings)
        app.state.infrastructure = type("LocalInfrastructure", (), {"sqlite": None})()
        app.dependency_overrides[base.runtime_factory] = lambda: lambda **_: nullcontext(runtime)
        old = [json.loads(line) for line in (data / "quality02d-attempts.jsonl").read_text(
            encoding="utf-8").splitlines()]
        if sum(len(row.get("calls", [])) for row in old) != 1 or any("case_id" in row for row in old):
            raise ValueError("Unexpected prior provider call history")
        order = [[cid, "candidate"] for cid in ("U26", "H01", "H02")] if targeted else prereg["order"]
        output = "quality02d-targeted-attempts.jsonl" if targeted else "quality02d-panel-attempts.jsonl"
        with (data / output).open("x", encoding="utf-8") as out:
            write_record(out, {"hashes": expected, "snapshot_before": snapshot, "order": order})
            with base.TestClient(app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 31000)) as api:
                for cid, arm in order:
                    time.sleep(5)
                    client = ObservedClient(llm_settings, "D")
                    app.dependency_overrides[base.service_factory] = lambda: (
                        lambda rt: partial(base.workspace, rt, client=client))
                    started = time.monotonic()
                    readers = []
                    create_reader = partial(service.Retrieval, seconds=120)

                    def tracked_reader(*args, **kwargs):
                        reader = create_reader(*args, **kwargs)
                        readers.append((reader, reader.calls))
                        return reader

                    with (patch.object(service, "Retrieval", tracked_reader),
                          patch.object(qu, "SYSTEM", prompts[arm])):
                        response = api.post("/api/v1/graphrag/query", json={
                            **cases[cid], "cloud_approved": True, "experimental": "initial"})
                    result = response.json()
                    (result.get("experiment") or {}).pop("archive_grants", None)
                    write_record(out, {"case_id": cid, "arm": arm, "http_status": response.status_code,
                                       "elapsed_ms": round((time.monotonic()-started)*1000),
                                       "reader_calls": sum(limit - reader.calls for reader, limit in readers),
                                       "result": result, "calls": client.calls})
                    if response.status_code != 200 or len(client.calls) != 1:
                        break
                    if client.calls[0].get("error") in ("AUTHENTICATION", "RATE_LIMIT"):
                        break
                    if (client.calls[0].get("diagnostic") or {}).get("http_status") in (400, 422):
                        break
            write_record(out, {"snapshot_after": base.fingerprint(runtime, contexts)})


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--resume", action="store_true")
    mode.add_argument("--targeted", action="store_true")
    args = parser.parse_args()
    main(True, targeted=args.targeted)
