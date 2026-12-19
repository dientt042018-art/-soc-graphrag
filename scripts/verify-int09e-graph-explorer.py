"""Verify the running loopback Explorer against the accepted KG.INT.01D readback."""

import argparse
import base64
import json
from hashlib import sha256
from pathlib import Path
from urllib.request import ProxyHandler, Request, build_opener

BASELINE_SHA256 = "735ef1c5bd7f0b8db2cd0fe31b77cac422cae1fc59a3e4f03698737ee2d6748d"
CLASSES = (2004, 3002, 4001, 4002, 4003)
SEEDS = {"EC.01": "alert", "EC.02": "dns", "EC.03-O": "ssh_login_accepted"}


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def read_pages(query, operation, collection, key, **params):
    rows = {}
    offset = 0
    while True:
        bundle = query(operation, **params, limit=20, offset=offset)
        require(bundle["status"] in ("FOUND", "PARTIAL", "EMPTY"), "Search failed")
        for row in bundle["data"][collection]:
            identifier = row["props"][key]
            require(identifier not in rows, "Duplicate result on another page")
            rows[identifier] = row["props"]
        following = bundle["metadata"]["next_offset"]
        if following is None:
            return rows
        require(following == offset + 20, "Pagination did not advance by a full page")
        offset = following


def verify(query, baseline):
    rows = read_pages(query, "FindEvents", "events", "record_id")
    expected = baseline["graph"]
    require({key: p["projection_fingerprint"] for key, p in rows.items()} == expected["fingerprints"],
            "Event ID/fingerprint set differs from baseline")
    entities = {}
    for entity_type in ("IPAddress", "Account", "Device", "Domain", "URL"):
        entities.update(read_pages(query, "FindEntities", "entities", "entity_id", entity_type=entity_type))
    require(set(entities) == set(expected["entity_ids"]), "Entity membership differs from baseline")
    inspections = {}
    for class_uid in CLASSES:
        page = read_pages(query, "FindEvents", "events", "record_id", filters={"class_uid": class_uid})
        require(set(page) == {key for key, p in rows.items() if p["class_uid"] == class_uid},
                "Class filter mismatch")
        rid = min(page)
        event = page[rid]
        filtered = query("FindEvents", filters={"class_uid": class_uid, "source_id": event["source_id"]})
        require(filtered["data"]["events"] and all(
            item["props"]["source_id"] == event["source_id"] for item in filtered["data"]["events"]),
            "Source filter mismatch")
        detail = query("GetEvent", record_id=rid)
        require(detail["status"] == "FOUND" and detail["data"]["events"][0]["props"] == event,
                "Event detail mismatch")
        summary = query("InspectEvidence", record_id=rid)
        full = query("InspectEvidence", record_id=rid, raw_ordinal=0)
        proof = full["data"]["traceability"]
        raw = full["data"]["raw"]
        normalized = full["data"]["normalized"]
        require(summary["status"] == full["status"] == "FOUND" and summary["data"]["raw"] is None,
                "Raw opt-in contract mismatch")
        require(summary["data"]["traceability"] == proof and proof["status"] == "VERIFIED" and
                proof["scope"]["status"] == "VERIFIED_REPLAY_SCOPE" and all(proof["checks"].values()) and
                proof["projection_fingerprint"] == event["projection_fingerprint"],
                "Lineage/traceability contract mismatch")
        require(sha256(normalized["payload_json"].encode()).hexdigest() == event["payload_sha256"] and
                sha256(base64.b64decode(raw["payload"], validate=True)).hexdigest() ==
                proof["raw_references"][0]["payload_sha256"], "Archived payload digest mismatch")
        edge_ids = {edge["props"]["rel_id"] for edge in detail["data"]["relationships"]}
        require(edge_ids <= set(expected["relationship_ids"]) and edge_ids ==
                {edge["props"]["rel_id"] for edge in full["data"]["relationships"]},
                "Verified relationship IDs differ")
        for entity in detail["data"]["entities"]:
            eid = entity["props"]["entity_id"]
            expanded = read_pages(query, "ExpandEntity", "events", "record_id", entity_id=eid)
            require(rid in expanded, "Expansion omitted a verified neighbor")
            sample = query("ExpandEntity", entity_id=eid, limit=1)
            require(not sample["data"]["relationships"], "Expansion invented relationship detail")
        inspections[class_uid] = {"event_id": rid, "traceability_verified": True, "raw_opt_in_verified": True}
    matches = {}
    for rule, event_type in SEEDS.items():
        pairs = set()
        for rid, row in rows.items():
            if row["source_event_type"] != event_type:
                continue
            bundle = query("CorrelateEvent", record_id=rid, rule=rule)
            require(bundle["status"] != "ERROR" and not bundle["data"]["relationships"],
                    "Correlation reported an error or a new graph edge")
            for item in bundle["data"]["correlations"]:
                require(not item["physical_edge"], "Correlation was presented as a physical edge")
                pairs.add((rid, item["matched_record_id"]))
        known = {(baseline["record_ids"][a], baseline["record_ids"][b]) for a, b in expected["matches"][rule]}
        require(pairs == known, f"Correlation ID set differs for {rule}")
        matches[rule] = len(pairs)
    for rule in expected["strict_blocked"]:
        bundle = query("CorrelateEvent", record_id=min(rows), rule=rule)
        require(bundle["status"] == "UNAVAILABLE" and bundle["metadata"]["correlation_status"] == "BLOCKED",
                "Strict correlation unexpectedly available")
    return {"status": "PASS", "events": len(rows), "entities": len(entities), "classes": inspections,
            "matches": matches, "strict_blocked": expected["strict_blocked"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8010)
    parser.add_argument("--baseline", type=Path, default=Path("docs/kg_int01d_final_graph.json"))
    args = parser.parse_args()
    origin = f"http://127.0.0.1:{args.port}"
    opener = build_opener(ProxyHandler({}))
    accepted = args.baseline.read_bytes()
    require(sha256(accepted).hexdigest() == BASELINE_SHA256, "KG.INT.01D baseline digest mismatch")

    def query(operation, **args):
        body = json.dumps({"operation": operation, **args}).encode()
        request = Request(origin + "/api/explorer", data=body,
                          headers={"Content-Type": "application/json", "Origin": origin})
        with opener.open(request, timeout=30) as result:
            require(result.headers["Cache-Control"] == "no-store", "Evidence responses must not be cached")
            return json.load(result)

    print(json.dumps(verify(query, json.loads(accepted)), indent=2))


if __name__ == "__main__":
    main()
