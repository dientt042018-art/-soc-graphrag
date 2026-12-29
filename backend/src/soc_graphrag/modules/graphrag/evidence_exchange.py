"""Workspace-owned evidence membership and scoped re-verification for Explorer."""

import json
from time import monotonic, time_ns
from uuid import UUID, uuid4

from soc_graphrag.modules.auth.models import current
from soc_graphrag.modules.auth.repository import require_current

from .context import load_catalog
from .graph_retrieval import Authority, Correlate, Inspect, Retrieval
from .graph_retrieval.reader import DeadlineDriver
from .response_generation import redact

MAX_SELECTION = 8
LIFETIME_MS = 900_000
DEADLINE = 12.0


def now_ms():
    return time_ns() // 1_000_000


def key(reference):
    return json.dumps([reference["stage"], reference["kind"], reference["key"]], separators=(",", ":"))


def members(result, *, scopes):
    """Persist references only, from the published Workspace projection."""
    graph = result["graph"]
    events = {n["props"]["record_id"]: n["props"]["projection_fingerprint"]
              for n in graph["events"] if n["props"].get("projection_fingerprint") and n["props"].get("scope_eligible") is not False
              and not n["props"].get("redacted")}
    entities = {n["props"]["entity_id"]: n["props"] for n in graph["entities"]}
    items = {}
    for evidence in result["evidence"]:
        ref = evidence["reference"]
        value = evidence["data"]
        record, entity, edges, pair = None, None, [], None
        kind = ref["kind"]
        if kind == "events":
            record = ref["key"]
        elif kind == "entities":
            entity = ref["key"]
        elif kind == "relationships":
            entity = value.get("entity_id")
            edges = value.get("edges", [])
            expected = {value.get("event_id"), value.get("other_id")} - {None}
            if len(edges) != len(expected) or not expected or not entity or (
                {e["record_id"] for e in edges} != expected or any(e["entity_id"] != entity for e in edges)
            ):
                continue
        elif kind == "correlations":
            if value.get("rule") not in {"EC.01", "EC.02", "EC.03-O"} or not value.get("version"):
                continue
            if not any(output["complete"] and any(match.get("citation") == ref["key"] for match in output.get("matches", []))
                       for section in result.get("experiment", {}).get("sections", [])
                       for output in section["outputs"]):
                continue
            pair = {field: value[field] for field in ("seed_id", "match_id", "rule", "version", "outcome")}
        else:
            continue
        ids = ([record] if record else [edge["record_id"] for edge in edges])
        if pair:
            ids += [pair["seed_id"], pair["match_id"]]
        if any(rid not in events for rid in ids) or (entity and (
            entity not in entities or entities[entity].get("scope_eligible") is False or entities[entity].get("redacted") or
            entities[entity].get("identity_scope") not in scopes
        )):
            continue
        items[key(ref)] = {"events": {rid: events[rid] for rid in ids},
                           "entities": [entity] if entity else [],
                           "edges": {e["props"]["rel_id"]: [e["record_id"], e["entity_id"], e["type"]] for e in edges},
                           "pair": pair}
    return items


def register(runtime, result):
    authority = result.get("effective_authority")
    if not authority or not (items := members(result, scopes=authority["scopes"])):
        return
    sync = runtime.sync
    binding = sync.state.binding(authority["target"], sync.target.database_id)
    if not binding or str(runtime.catalog.target_id) != authority["target"]:
        return
    response = str(uuid4())
    document = json.dumps({"authority": authority, "generation": binding.generation,
                           "owner": binding.owner_path_sha256, "items": items}, separators=(",", ":"))
    if len(document.encode()) > 524288:
        return
    with sync.state.database.connect(immediate=True) as db:
        principal = current()
        require_current(db, principal)
        db.execute("DELETE FROM workspace_evidence_manifest WHERE expires_ms<=?", (now_ms(),))
        db.execute("INSERT INTO workspace_evidence_manifest VALUES (?,?,?,?,?)",
                   (response, now_ms() + LIFETIME_MS, document, principal.user_id, principal.session_id))
    result["evidence_response_id"] = response
    result["importable_evidence"] = [e["reference"] for e in result["evidence"] if key(e["reference"]) in items]


def manifest(database, response, requested):
    keys = [key(ref) for ref in requested]
    if not keys or len(keys) > MAX_SELECTION or len(set(keys)) != len(keys):
        raise ValueError("Selection")
    with database.read_only() as db:
        principal = current()
        require_current(db, principal)
        row = db.execute("SELECT document FROM workspace_evidence_manifest WHERE id=? AND expires_ms>? AND user_id=? AND session_id=?",
                         (response, now_ms(), principal.user_id, principal.session_id)).fetchone()
    if not row:
        raise ValueError("Expired or unknown evidence response")
    claim = json.loads(row[0])
    if any(ref not in claim["items"] for ref in keys):
        raise ValueError("Unknown evidence key")
    return {**claim, "response": response, "items": {ref: claim["items"][ref] for ref in keys}}


def verify(local, claim, deadline):
    if monotonic() >= deadline:
        raise TimeoutError("Evidence verification exceeded its deadline")
    raw = claim["authority"]
    if (local.target_id, local.environment_id) != (raw["target"], raw["environment"]):
        raise ValueError("Target")
    sync = local.service
    binding = sync.state.binding(raw["target"], sync.target.database_id)
    if not binding or binding.generation != claim["generation"] or binding.owner_path_sha256 != claim["owner"]:
        raise ValueError("Binding")
    catalog = load_catalog(sync.state.database, target_id=UUID(raw["target"]),
                           target_name=sync.target.database, plan=sync.replay_plan)
    env = next(env for env in catalog.environments if str(env.id) == raw["environment"])
    sources = {str(source.id): source.scopes for source in env.sources}
    if not set(raw["sources"]) <= sources.keys() or not set(raw["scopes"]) <= {
        scope for source in raw["sources"] for scope in sources[source]
    }:
        raise ValueError("Authority changed")
    seconds = deadline - monotonic()
    if seconds <= 0:
        raise TimeoutError("Evidence verification exceeded its deadline")
    reader = Retrieval(sync, Authority(**{**raw, "sources": tuple(raw["sources"]), "scopes": tuple(raw["scopes"])}),
                       calls=40, max_reads=800, seconds=seconds)
    reader.driver = DeadlineDriver(sync.target.driver, deadline, retry=False)
    pins, entities, links, pairs = {}, set(), {}, []
    for item in claim["items"].values():
        for rid, pin in item["events"].items():
            if rid in pins and pins[rid] != pin:
                raise ValueError("Conflicting pins")
            pins[rid] = pin
        entities.update(item["entities"])
        links.update(item["edges"])
        if item["pair"] and item["pair"] not in pairs:
            pairs.append(item["pair"])
    verified = reader.resolve_evidence(pins, sorted(entities))
    edges = {edge["props"]["rel_id"]: edge for edge in verified["relationships"]}
    if any(rid not in edges or [edges[rid]["record_id"], edges[rid]["entity_id"], edges[rid]["type"]] != endpoints
           for rid, endpoints in links.items()):
        raise ValueError("Occurrence")
    for entity in entities:
        result = reader.run(Inspect(entity, "entity"))
        if result.status != "COMPLETE":
            raise ValueError("Identity unavailable")
    overlays = []
    for pair in pairs:
        result = reader.run(Correlate(pair["seed_id"], pair["rule"]))
        if result.status != "COMPLETE" or result.data.get("rule_version") != pair["version"]:
            raise ValueError("Rule coverage")
        match = next((m for m in result.data["matches"]
                      if m["event"]["props"]["record_id"] == pair["match_id"]), None)
        if not match or match["outcome"] != pair["outcome"] or (
            match["event"]["props"]["projection_fingerprint"] != pins[pair["match_id"]] or
            result.data["seed"]["props"]["projection_fingerprint"] != pins[pair["seed_id"]]
        ):
            raise ValueError("Pair unavailable")
        overlays.append(dict(seed_record_id=pair["seed_id"], matched_record_id=pair["match_id"],
                             rule=pair["rule"], rule_version=pair["version"], outcome=match["outcome"],
                             reason=match["reason"], physical_edge=False, fields=result.data.get("rule_fields") or [],
                             coverage="RULE_RETRIEVED_CANDIDATES_ONLY", complete=True))
    return redact(dict(events=reader._publish(verified["events"]), entities=verified["entities"],
                       relationships=[edges[rid] for rid in links], overlays=overlays))
