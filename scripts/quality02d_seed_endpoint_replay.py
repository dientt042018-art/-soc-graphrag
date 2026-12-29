"""Audit endpoint errors and replay hand-corrected sequences with no provider calls."""
import hashlib
import json
from collections import Counter
from pathlib import Path
from unittest.mock import patch

import deepseek_quality01b as base
from quality02d_compare import compare
from soc_graphrag.infrastructure.llm import StructuredResponse
from soc_graphrag.modules.graphrag.query_understanding import understanding as qu


def main():
    data = base.DATA
    trace_path = data / "quality02d-panel-attempts.jsonl"
    trace = trace_path.read_bytes()
    attempts = [r for line in trace.decode().splitlines() if "case_id" in (r := json.loads(line))]
    reg = json.loads((data / "quality02d-preregistered.json").read_text(encoding="utf-8"))
    candidate = Path(__file__).with_name("quality02d_seed_endpoint_candidate.txt").read_text(encoding="utf-8").format(
        classes=", ".join(qu.CLASSES), subtypes=", ".join(sorted(qu.SUBTYPES)))
    correction = []
    audit = []
    settings = base.Settings()
    plan = base.PROJECT_ROOT / settings.graphrag_replay_plan if settings.graphrag_replay_plan else None
    dataset = base.PROJECT_ROOT / settings.graphrag_replay_dataset if settings.graphrag_replay_dataset else None
    with base.open_runtime(settings=settings, replay_plan=plan, replay_dataset=dataset) as runtime:
        corpus = json.loads((data / "simp01b/adjudication.json").read_text(encoding="utf-8-sig"))
        contexts = [runtime.catalog.resolve(base.build_request(base.WorkspaceQuery.model_validate(
            {**r["workspace_request"], "cloud_approved": True}), runtime.catalog))
            for r in sorted(corpus, key=lambda item: item["case_id"])]
        assert base.fingerprint(runtime, contexts) == reg["snapshot"]
        for attempt in attempts:
            cid, arm = attempt["case_id"], attempt["arm"]
            experiment = attempt["result"]["experiment"]
            ops = experiment["operations"]
            sections = experiment["sections"]
            for index, (op, section) in enumerate(zip(ops, sections, strict=True)):
                reason = section.get("reason")
                seed = op.get("seed")
                upstream_status = sections[seed]["status"] if isinstance(seed, int) else None
                if reason == "Endpoint selector does not match upstream output":
                    upstream = ops[seed]
                    source = upstream["operation"]
                    if source == "correlate":
                        allowed = ("correlation_seed", "correlation_match")
                    elif source == "traverse" and not upstream.keys() & {"event", "status", "start_ms", "end_ms"}:
                        allowed = ("path_event", "path_entity")
                    else:
                        allowed = (None,)
                    audit.append({"case": cid, "arm": arm, "index": index, "seed": seed,
                                  "endpoint": op.get("endpoint"), "upstream_operation": source,
                                  "upstream_status": upstream_status,
                                  "allowed_for_declared_output": allowed,
                                  "class": "direct" if op.get("endpoint") not in allowed else "cascade"})
                elif section["status"] in ("INCOMPLETE_DEPENDENCY", "NO_SEEDS"):
                    audit.append({"case": cid, "arm": arm, "index": index, "seed": seed,
                                  "upstream_status": upstream_status, "class": section["status"]})
            if cid not in ("U26", "H01", "H02"):
                continue
            fixed = [dict(op) for op in ops]
            if cid == "U26" and arm == "P0":
                # EntitySearch is blocked by the identity scope. Reuse the observed-account seed from P1.
                observed = next(r["result"]["experiment"]["operations"][0] for r in attempts
                                if r["case_id"] == cid and r["arm"] == "P1")
                fixed = [dict(observed), {**fixed[-1], "seed": 0}]
            fixed[1].pop("endpoint", None)
            if cid == "H02":
                fixed[2]["endpoint"] = "path_entity"

            class Replay:
                def generate(self, system, _text, schema):
                    assert system == candidate and schema == qu.SPECIFIC
                    return StructuredResponse(json.dumps({"requests": fixed}))

            request = base.build_request(base.WorkspaceQuery.model_validate(
                reg["panel"][cid]), runtime.catalog)
            with patch.object(qu, "SYSTEM", candidate):
                result = base.workspace(runtime, request, client=Replay())
            result["experiment"].pop("archive_grants", None)
            comparison = compare({"case_id": cid, "arm": arm, "result": result, "reader_calls": None,
                                  "calls": [], "elapsed_ms": 0}, reg["oracle"][cid])
            assert all(comparison["checks"].values()), comparison
            if cid == "H02":
                oracle = reg["oracle"][cid]["paths"]["rows"]
                sections = result["experiment"]["sections"]
                actual_alert_edges = {r["edge_id"] for output in sections[1]["outputs"] for r in output["rows"]}
                actual_flow_ids = {r["record_id"] for output in sections[2]["outputs"] for r in output["rows"]}
                assert actual_alert_edges == {r["alert_edge"] for r in oracle}
                assert actual_flow_ids == {r["flow"] for r in oracle}
            correction.append({"comparison": comparison, "result": result})
        assert base.fingerprint(runtime, contexts) == reg["snapshot"]
    assert trace_path.read_bytes() == trace
    counts = dict(Counter(row["class"] for row in audit))
    assert counts["direct"] + counts["cascade"] == 18 and len(correction) == 6
    schema = json.dumps(qu.SPECIFIC, sort_keys=True, separators=(",", ":")).encode()
    record = {"audit_counts": counts, "audit": audit, "replays": correction,
              "fingerprints": {"instruction": hashlib.sha256(candidate.encode()).hexdigest(),
                               "schema": hashlib.sha256(schema).hexdigest(),
                               "original_trace": hashlib.sha256(trace).hexdigest()}}
    (data / "quality02d-seed-endpoint-replay.json").write_text(
        json.dumps(record, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    (data / "quality02d-seed-endpoint-candidate.txt").write_bytes(candidate.encode())
    print(json.dumps({"counts": counts, "replays": len(correction), "fingerprints": record["fingerprints"]}))


if __name__ == "__main__":
    main()
