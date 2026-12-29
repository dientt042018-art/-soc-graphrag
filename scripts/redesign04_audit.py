"""Check projected evidence against independent oracles and provider fallback."""
import json
import re
from pathlib import Path

root = Path("data")
identity_oracle = json.loads((root / "redesign02d-results.json").read_text(encoding="utf-8"))
prior = json.loads((root / "simp06-deterministic.json").read_text(encoding="utf-8"))
audit = []
for group in ("frozen", "live"):
    path = root / f"redesign04-{group}.jsonl"
    if not path.exists():
        continue
    for line in path.read_text(encoding="utf-8").splitlines():
        item = json.loads(line)
        cid = item["case"]
        response = item["response"]
        refs = response["citations"]
        outputs = [block for section in response["sections"] for block in section["outputs"]]
        rows = [row for block in outputs for row in block.get("rows", [])]
        events = {row["record_id"]: row for row in rows if "record_id" in row}
        counts = [block["count"] for block in outputs if block.get("exact")]
        expected = item["expected"]
        match = {}
        if cid in ("U01", "U10", "U30"):
            match["count"] = counts == [sum(expected["candidate_counts"].values())]
            if cid == "U10":
                match["groups"] = {str(g["value"]): g["count"] for out in outputs
                                   for g in out.get("groups", [])} == expected["candidate_counts"]
        if cid in ("U05", "U16", "U44"):
            gold = {row["id"]: row for row in expected["candidate_evidence"]}
            match["event_ids_and_times"] = {rid: row["record_time_ms"] for rid, row in events.items()} == {
                rid: row["time"] for rid, row in gold.items()
            }
            if cid == "U44":
                match["missing_fields"] = match["event_ids_and_times"] and all(
                    (actual.get(prop) is None) == (gold[rid][field] is None)
                    for rid, actual in events.items()
                    for prop, field in (("src_ip", "src"), ("dst_ip", "dst"), ("status_id", "status"))
                )
        if cid in ("U28", "U40"):
            oracle = sorted((row["id"], row["scope"]) for row in identity_oracle[cid]["reference_identities"])
            match["identity"] = sorted((row["entity_id"], row["identity_scope"]) for row in rows
                                      if "entity_id" in row and "identity_scope" in row) == oracle
            if cid == "U40":
                match["ssh"] = sorted(events) == sorted(row["id"] for row in expected["candidate_evidence"]
                                                       if row["kind"] == "ssh_login_accepted")
        if (item.get("canonical") or {}).get("pairs") is not None:
            pairs = sorted((pair["seed_id"], pair["match_id"]) for block in outputs for pair in block.get("matches", []))
            match["pairs"] = pairs == sorted(tuple(pair[:2]) for pair in item["canonical"]["pairs"])
            match["coverage"] = len([block for block in outputs if block.get("seed_coverage") == "MATCHED"]) == item["canonical"]["seeds"]
        if cid == "U11":
            match["verified_empty"] = any(block.get("exists") is False and block["complete"] for block in outputs)
        if cid == "U38":
            match["subtypes"] = set(expected["candidate_counts"]) <= {row["source_event_type"] for row in events.values()}
        if cid == "U48":
            match["limitation"] = not refs and [section["status"] for section in response["sections"]] == ["UNSUPPORTED"]
        if cid == "U45":
            match["clarification"] = not refs and [section["status"] for section in response["sections"]] == ["CLARIFY"]
        checks = {
            "rows_resolve": all(row.get("citation") in refs for row in rows),
            "analysis_pointers_resolve": all(ref in refs for line in response["observations"]
                                            for ref in re.findall(r"\[(E\d+)\]", line)),
            "timeline_sorted": all([
                row["record_time_ms"] for row in block.get("rows", []) if row.get("record_time_ms") is not None
            ] == sorted(row["record_time_ms"] for row in block.get("rows", []) if row.get("record_time_ms") is not None)
                for block in outputs if all("record_id" in row for row in block.get("rows", []))),
        }
        if item.get("fallback"):
            fallback = item["fallback"]
            checks["fallback_integrity"] = (
                fallback["citations"] == refs and fallback["sections"][:-1] == response["sections"]
                and fallback["sections"][-1]["status"] == "ERROR" and fallback.get("analysis_error") == "API_FAILURE"
            )
        baseline = prior.get(cid, prior.get(f"{cid}-seed", {}))
        entry = {"group": group, "case": cid, "exact": match, "projection": checks,
                 "citations": len(refs), "simp06_same_case_available": bool(baseline),
                 "model_calls": response["model_calls"], "analysis_error": response.get("analysis_error"),
                 "observations": response["observations"]}
        audit.append(entry)
        print(group, cid, match, checks, entry["analysis_error"], flush=True)
(root / "redesign04-audit.json").write_text(json.dumps(audit, indent=2, ensure_ascii=False), encoding="utf-8")
