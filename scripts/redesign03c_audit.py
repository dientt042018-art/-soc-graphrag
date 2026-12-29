"""Compare live evidence against independent SIMP.01B and REDESIGN.02D oracles."""
import json
from pathlib import Path

root = Path("data")
rows = [json.loads(line) for line in (root / "redesign03c-live.jsonl").read_text(encoding="utf-8").splitlines()]
identities = json.loads((root / "redesign02d-results.json").read_text(encoding="utf-8"))
count_cases = {"U01", "U10", "U22", "U30"}
event_cases = {"U02", "U05", "U16", "U23", "U44"}
partition = json.loads((root / "redesign03b-deterministic.json").read_text(encoding="utf-8"))
audit = []
for row in rows:
    cid, group = row["case"], row["group"]
    expected = row["expected"]
    items = [result for branch in row.get("results", []) for result in branch["results"]]
    data = [item["data"] for item in items]
    check = {}
    counts = [item["count"] for item in data if "count" in item]
    pairs = sorted({
        (item["seed"]["props"]["record_id"], match["event"]["props"]["record_id"])
        for item in data for match in item.get("matches", [])
    })
    seen_events = {
        body["props"]["record_id"]: body["props"]["record_time_ms"]
        for item in data for body in item.get("items", []) if "record_id" in body.get("props", {})
    }
    seen_identities = sorted(
        (body["props"]["entity_id"], body["props"]["identity_scope"])
        for item in data for body in item.get("items", []) if "entity_id" in body.get("props", {})
    )
    if group == "novel":
        if cid == "U16":
            check["independent_exists"] = [item.get("exists") for item in data] == [True, True]
        elif cid == "U19":
            check["count"] = counts == [12]
    elif cid in count_cases:
        check["count"] = counts == [sum(expected["candidate_counts"].values())]
        if cid == "U10":
            check["groups"] = {g["value"]: g["count"] for item in data for g in item.get("groups", [])} == expected["candidate_counts"]
    elif cid in event_cases:
        check["events"] = seen_events == {body["id"]: body["time"] for body in expected["candidate_evidence"]}
        if cid in ("U16", "U23"):
            exists = [item["exists"] for item in data if "exists" in item]
            if exists:
                check.pop("events")
                check["exists"] = exists == ([True, True] if cid == "U16" else [True])
    if (row.get("canonical") or {}).get("pairs") is not None:
        check["pairs"] = pairs == sorted(tuple(pair[:2]) for pair in row["canonical"]["pairs"])
        seed_checks = [item for item in items if "seed_coverage" in item["data"]]
        check["pair_coverage"] = (
            len(seed_checks) == row["canonical"]["seeds"]
            and all(item["status"] in ("COMPLETE", "EMPTY")
                    and item["data"]["seed_coverage"] in ("MATCHED", "UNMATCHED")
                    for item in seed_checks)
        )
    if cid in ("U28", "U40"):
        check["identities"] = seen_identities == sorted(
            (item["id"], item["scope"]) for item in identities[cid]["reference_identities"]
        )
        if cid == "U40":
            actual_ssh = {path["event_id"] for item in data for path in item.get("items", []) if "event_id" in path}
            actual_ssh.update(seen_events)
            filtered = [branch for req, branch in zip(row.get("requests", []), row.get("results", []), strict=False)
                        if req.get("operation") == "traverse" and req.get("event") == "ssh_login_accepted"]
            if filtered:
                expected_partitions = {identity[0]: set(ids) for identity, ids in
                                       zip(partition["identities"], partition["by_identity"], strict=True)}
                observed_partitions = {
                    result["data"]["seed"]["props"]["entity_id"]: {
                        x["props"]["record_id"] for x in result["data"]["items"]
                    } for branch in filtered for result in branch["results"]
                    if result["status"] == "COMPLETE" and result["data"].get("seed")
                }
                check["identity_partitions"] = observed_partitions == expected_partitions
            check["ssh_path_events"] = actual_ssh == {event["id"] for event in expected["candidate_evidence"]
                                                     if event["kind"] == "ssh_login_accepted"}
    if cid == "U11":
        check["empty"] = len(items) == 1 and items[0]["status"] == "EMPTY"
    if cid == "U29":
        if any("exists" in item for item in data):
            check["exists"] = any(item.get("exists") is True for item in data)
        else:
            check["events"] = seen_events == {body["id"]: body["time"] for body in expected["candidate_evidence"]}
    if cid in ("U41", "U45", "U48"):
        expected_status = "UNSUPPORTED" if cid == "U48" else "CLARIFY"
        check["no_retrieval_and_expected_decision"] = not items and [
            branch["status"] for branch in row.get("results", [])
        ] == [expected_status]
    note = {key: row[key] for key in ("case", "group", "arm", "provider_error", "invalid_output") if key in row}
    audit.append({**note, "checks": check})
    print(row["arm"], group, cid, {**check}, note.get("provider_error", ""), flush=True)
(root / "redesign03c-evidence-audit.json").write_text(json.dumps(audit, indent=2), encoding="utf-8")
