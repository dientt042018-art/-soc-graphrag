"""Scripted Workspace and read-only Neo4j experiments for QUALITY.02A."""
import argparse
import hashlib
import hashlib
import json
from functools import partial
from pathlib import Path
from unittest.mock import patch

from deepseek_quality01b import DATA, PROJECT_ROOT, Settings, WorkspaceQuery, build_request, fingerprint, open_runtime
from soc_graphrag.infrastructure.llm import StructuredResponse
from soc_graphrag.modules.graphrag.graph_retrieval import Authority, Inspect, Retrieval, Traverse
from soc_graphrag.modules.graphrag import service
from soc_graphrag.modules.graphrag.query_understanding import understanding
from soc_graphrag.modules.graphrag.workspace import workspace


EVENT = """e.environment_id=$env AND e.source_id IN $sources
AND e.record_time_ms >= $start AND e.record_time_ms <= $end
AND any(s IN $scopes WHERE s IN [e.host_scope,e.sensor_scope,e.account_observation_scope])"""
IDENTITY = "n.environment_id=$env AND n.identity_scope IN $scopes"
EDGE = """MATCH (e:Event)-[r]->(n:Entity)
WHERE """ + EVENT + " AND " + IDENTITY
SOURCE = EDGE + " AND type(r)='SOURCE_IP' AND n.entity_type='IPAddress' AND n.identity_value=$ip"


def operation(name, **kwargs):
    return {"operation": name, **kwargs}


def authority_for(runtime, request):
    ctx = runtime.catalog.resolve(request)
    environment = next(e for e in runtime.catalog.environments if e.id == ctx.environment_id)
    sources = tuple(str(s.id) for s in environment.sources if
                    (s.id == ctx.selected_source_id if ctx.selected_source_id
                     else ctx.allow_all_sources or s.id in ctx.allowed_source_ids))
    return Authority(str(ctx.graph_target_id), str(ctx.environment_id), sources,
                     (ctx.selected_scope,) if ctx.selected_scope else ctx.allowed_scopes,
                     request.time.start_ms if request.time and request.time.start_ms is not None else 0,
                     request.time.end_ms if request.time and request.time.end_ms is not None else 2**53-1)


def main(composable=False, grounding=False):
    settings = Settings()
    fixtures = {r["case_id"]: r["workspace_request"] for r in json.loads(
        (DATA / "simp01b/adjudication.json").read_text(encoding="utf-8-sig"))}
    plan = PROJECT_ROOT / settings.graphrag_replay_plan if settings.graphrag_replay_plan else None
    dataset = PROJECT_ROOT / settings.graphrag_replay_dataset if settings.graphrag_replay_dataset else None
    rows, queries, controls = {}, {}, {}
    p0 = understanding.SYSTEM
    p1 = (Path(__file__).with_name("quality02c_p1.txt").read_text(encoding="utf-8").format(
        classes=", ".join(understanding.CLASSES), subtypes=", ".join(sorted(understanding.SUBTYPES))))
    with open_runtime(settings=settings, replay_plan=plan, replay_dataset=dataset) as runtime:
        requests = {k: build_request(WorkspaceQuery.model_validate(v), runtime.catalog) for k, v in fixtures.items()}
        contexts = [runtime.catalog.resolve(requests[k]) for k in sorted(requests)]
        before = fingerprint(runtime, contexts)
        checkpoint = json.loads((DATA / "quality01-checkpoint.json").read_text(encoding="utf-8"))
        if before["graph_sha256"] != checkpoint["graph"]["sha256"]:
            raise ValueError("Unexpected graph snapshot")

        def oracle(label, fixture, query, **params):
            authority = authority_for(runtime, requests[fixture])
            target = runtime.sync.target
            queries[label] = query
            with target.driver.session(database=target.database, default_access_mode="READ") as session:
                return [dict(r) for r in session.run(
                    query, env=authority.environment, sources=list(authority.sources),
                    scopes=list(authority.scopes), start=authority.start_ms, end=authority.end_ms, **params)]

        def run(label, fixture, *ops):
            class Scripted:
                def generate(self, system, _text, schema):
                    assert system == expected_instruction and schema == understanding.SPECIFIC
                    return StructuredResponse(json.dumps({"requests": ops}))

            expected_instruction = p0
            result = workspace(runtime, requests[fixture], client=Scripted())
            result["experiment"].pop("archive_grants", None)
            if grounding:
                expected_instruction = p1
                with patch.object(understanding, "SYSTEM", p1):
                    candidate = workspace(runtime, requests[fixture], client=Scripted())
                candidate["experiment"].pop("archive_grants", None)
                controls[label] = all(result[key] == candidate[key] for key in
                                      ("status", "context", "evidence", "response", "graph", "stages", "experiment"))
            rows[label] = {"authority_fixture": fixture, "result": result}
            return result["experiment"]["sections"]

        ip = oracle("choose_ip", "U15", EDGE + """
AND type(r)='SOURCE_IP' AND n.entity_type='IPAddress'
AND e.source_event_type IN ['alert','http_request']
WITH n.identity_value AS value, collect(DISTINCT e.source_event_type) AS types
WHERE size(types)=2 RETURN value ORDER BY value LIMIT 1""")[0]["value"]
        events = oracle("event_filter", "U15", "MATCH (e:Event) WHERE " + EVENT + """
AND e.source_event_type='alert' AND (e.src_ip=$ip OR e.dst_ip=$ip)
RETURN DISTINCT e.record_id AS id ORDER BY id""", ip=ip)
        paths = oracle("source_paths", "U15", SOURCE + """
RETURN DISTINCT e.record_id AS event,n.entity_id AS entity,r.rel_id AS edge,e.source_event_type AS subtype
ORDER BY edge""", ip=ip)
        search = operation("search", event="alert", ip=ip)
        entities = operation("entities", entity="IPAddress", value=ip)
        incoming = operation("traverse", seed=0, role="source_ip", event="alert")
        canonical = operation("correlate", seed=0, rule="alert_flow")
        run("event_and_relationship", "U15", search, operation("traverse", seed=0, role="source_ip"))
        run("canonical", "U15", search, canonical)
        run("identity", "U15", entities)
        run("inspect_event", "U15", search, operation("inspect", seed=0))
        run("inspect_entity", "U15", entities, operation("inspect", seed=0))
        run("two_branches", "U15", entities, incoming,
            operation("traverse", seed=0, role="source_ip", event="http_request"))
        run("multihop_filtered", "U15", entities, incoming,
            operation("traverse", seed=1, role="source_ip"))
        run("multihop_unfiltered", "U15", entities, operation("traverse", seed=0, role="source_ip"),
            operation("traverse", seed=1, role="source_ip"))
        run("reverse_multihop", "U15", search, operation("traverse", seed=0, role="source_ip"),
            operation("traverse", seed=1, role="source_ip", event="http_request"))
        run("traverse_inspect", "U15", entities, incoming, operation("inspect", seed=1))
        run("inspect_traverse", "U15", search, operation("inspect", seed=0),
            operation("traverse", seed=1, role="source_ip"))
        run("traverse_correlate", "U15", entities, incoming, operation("correlate", seed=1, rule="alert_flow"))
        run("correlate_traverse", "U15", search, canonical, operation("traverse", seed=1, role="destination_ip"))
        run("correlate_inspect", "U15", search, canonical, operation("inspect", seed=1))
        if composable:
            run("path_endpoint_roundtrip", "U15", search, operation("traverse", seed=0, role="source_ip"),
                operation("traverse", seed=1, endpoint="path_entity", role="source_ip", event="flow"))
            run("repeated_path_endpoint", "U15", entities, incoming,
                operation("traverse", seed=1, role="source_ip"),
                operation("inspect", seed=2, endpoint="path_entity"),
                operation("correlate", seed=2, endpoint="path_event", rule="alert_flow"))
            run("match_endpoint_traverse", "U15", search, canonical,
                operation("traverse", seed=1, endpoint="correlation_match", role="destination_ip"))
            run("pair_endpoint_inspect", "U15", search, canonical,
                operation("inspect", seed=1, endpoint="correlation_match"),
                operation("inspect", seed=1, endpoint="correlation_seed"))
            run("invalid_endpoint_selection", "U15", search,
                operation("inspect", seed=0, endpoint="correlation_match"))
            run("distinct_scoped_ips", "U15", entities, operation("aggregate", seed=0, distinct="entity"))
            run("distinct_path_entities", "U15", search, operation("traverse", seed=0, role="source_ip"),
                operation("aggregate", seed=1, distinct="entity"))
            with patch.object(service, "Retrieval", partial(Retrieval, calls=2)):
                run("bounded_fanout", "U15", search, operation("traverse", seed=0, role="source_ip"),
                    operation("inspect", seed=1, endpoint="path_event"))
        for name, prefix in (("search", [search]), ("entity", [entities]),
                             ("traverse", [entities, incoming]), ("correlate", [search, canonical])):
            run(name + "_aggregate", "U15", *prefix, operation("aggregate", seed=len(prefix)-1))
        run("graph_aggregation", "U15", operation("aggregate", event="network_activity", group="source_event_type"))
        run("grouped_exists", "U15", operation("aggregate", group="source_event_type", exists=True))
        run("set_comparison_inputs", "U15", operation("search", event="alert", ip=ip),
            operation("search", event="http_request", ip=ip))
        run("temporal_inputs", "U15", operation("search", event="http_request", ip=ip))

        authority = authority_for(runtime, requests["U15"])
        seed = next(p for p in paths if p["subtype"] == "alert")
        two_hop = Retrieval(runtime.sync, authority).run(Traverse(seed["event"], "out", "SOURCE_IP", "SOURCE_IP"))
        other_event = EVENT.replace("e.", "other.")
        two_hop_oracle = oracle("two_hop", "U15", SOURCE + """
AND e.record_id=$seed MATCH (other:Event)-[s:SOURCE_IP]->(n)
WHERE other<>e AND """ + other_event + """
RETURN DISTINCT r.rel_id AS first,s.rel_id AS second ORDER BY first,second""", ip=ip, seed=seed["event"])
        aggregates = oracle("graph_aggregation", "U15", "MATCH (e:Event) WHERE " + EVENT + """
AND e.source_event_type IN ['alert','dns','flow']
RETURN e.source_event_type AS subtype,count(DISTINCT e) AS count ORDER BY subtype""")
        sets = oracle("sets", "U15", SOURCE + """
WITH n, collect(DISTINCT e.source_event_type) AS types
RETURN count(DISTINCT n) AS distinct_identities,
sum(CASE WHEN 'alert' IN types AND 'http_request' IN types THEN 1 ELSE 0 END) AS intersection,
sum(CASE WHEN 'alert' IN types AND NOT 'http_request' IN types THEN 1 ELSE 0 END) AS alert_only""", ip=ip)
        temporal = oracle("temporal", "U15", SOURCE + """
AND e.source_event_type='http_request'
RETURN toInteger(e.record_time_ms/60000) AS minute,count(DISTINCT e) AS count ORDER BY minute""", ip=ip)

        account = oracle("choose_account", "U26", "MATCH (e:Event) WHERE " + EVENT + """
AND e.source_event_type='ssh_login_accepted' AND e.account_label IS NOT NULL
RETURN DISTINCT e.account_label AS value ORDER BY value LIMIT 1""")[0]["value"]
        run("scoped_identity_negative", "U26", operation("entities", entity="Account", value=account))
        run("audit_correlation", "U26", operation("search", event="ssh_login_accepted", account=account),
            operation("correlate", seed=0, rule="ssh_audit"))
        audit = oracle("audit_pairs", "U26", "MATCH (e:Event),(a:Event) WHERE " + EVENT +
                       " AND " + EVENT.replace("e.", "a.") + """
AND e.source_event_type='ssh_login_accepted' AND e.account_label=$account
AND a.source_event_type IN ['user_auth','user_acct','user_start']
AND e.host_scope=a.host_scope AND e.account_observation_scope=a.account_observation_scope
AND e.sshd_pid>0 AND e.sshd_pid=a.audit_pid AND e.account_label=a.account_label AND e.src_ip=a.src_ip
AND abs(e.record_time_ms-a.record_time_ms)<=2000
RETURN DISTINCT e.record_id AS seed,a.record_id AS match ORDER BY seed,match""", account=account)
        identity_scope = oracle("identity_scope", "U26", """
MATCH (e:Event)-[:HAS_ACCOUNT]->(n:Entity)
WHERE """ + EVENT + """ AND n.environment_id=$env AND n.identity_value=$account
RETURN n.identity_scope IN $scopes AS permitted,count(DISTINCT n) AS identities""", account=account)
        if composable:
            run("restricted_account_endpoint", "U26",
                operation("search", event="ssh_login_accepted", account=account),
                operation("traverse", seed=0, role="observed_account"),
                operation("inspect", seed=1, endpoint="path_entity"))
            run("distinct_canonical_pairs", "U26",
                operation("search", event="ssh_login_accepted", account=account),
                operation("correlate", seed=0, rule="ssh_audit"),
                operation("aggregate", seed=1, distinct="pair"))
        if grounding:
            run("restricted_account_distinct", "U26",
                operation("search", event="ssh_login_accepted", account=account),
                operation("traverse", seed=0, role="observed_account"),
                operation("aggregate", seed=1, distinct="entity"))
            run("trusted_bounds", "U15", operation("search", event="alert", ip=ip, start_ms=0,
                                                  end_ms=2**53-1))

        def outputs(label, section):
            return rows[label]["result"]["experiment"]["sections"][section]["outputs"]

        def event_ids(label, section):
            return {r["record_id"] for o in outputs(label, section)
                    for r in o.get("rows", []) if "record_id" in r}

        def pair_ids(label):
            return {(m["seed_id"], m["match_id"]) for o in outputs(label, 1) for m in o.get("matches", [])}

        incoming_edges = {r["edge_id"] for o in outputs("event_and_relationship", 1) for r in o["rows"]}
        checks = {
            "event_ids_equal": event_ids("event_and_relationship", 0) == {r["id"] for r in events},
            "relationship_ids_equal": incoming_edges == {r["edge"] for r in paths
                if r["event"] in {e["id"] for e in events}},
            "entity_ids_equal": {r["entity_id"] for o in outputs("identity", 0) for r in o["rows"]}
                == {r["entity"] for r in paths},
            "branch_alert_ids_equal": event_ids("two_branches", 1) == {
                r["event"] for r in paths if r["subtype"] == "alert"},
            "branch_http_ids_equal": event_ids("two_branches", 2) == {
                r["event"] for r in paths if r["subtype"] == "http_request"},
            "canonical_seed_route_equal": pair_ids("canonical") == {
                (m["seed_id"], m["match_id"]) for o in outputs("traverse_correlate", 2)
                for m in o.get("matches", [])},
            "audit_pairs_equal": pair_ids("audit_correlation") == {(r["seed"], r["match"]) for r in audit},
            "aggregate_groups_equal": {r["value"]: r["count"] for o in outputs("graph_aggregation", 0)
                                       for r in o["groups"]} == {r["subtype"]: r["count"] for r in aggregates},
            "reader_two_hop_edges_equal": {(r["edge_id"], r["second_edge_id"])
                for r in two_hop.data["items"]} == {(r["first"], r["second"]) for r in two_hop_oracle},
        }
        scoped_reader = Retrieval(runtime.sync, authority_for(runtime, requests["U26"]))
        denied = scoped_reader.run(Inspect(seed["event"]))
        checks["out_of_authority_inspect_denied"] = denied.status == "DENIED" and not denied.data
        run("pagination", "U43", operation("search", event="http_request", ip=ip),
            operation("aggregate", event="http_request", ip=ip))
        total_http = oracle("pagination", "U43", "MATCH (e:Event) WHERE " + EVENT + """
AND e.source_event_type='http_request' AND (e.src_ip=$ip OR e.dst_ip=$ip)
RETURN count(DISTINCT e) AS count""", ip=ip)[0]["count"]
        checks["page_count_and_coverage"] = (len(event_ids("pagination", 0)) == min(total_http, 50)
            and outputs("pagination", 0)[0]["complete"] == (total_http <= 50)
            and outputs("pagination", 1)[0]["count"] == total_http)
        if composable:
            pair_set = pair_ids("canonical")
            checks.update(
                roundtrip_entity_dedup=(len(outputs("path_endpoint_roundtrip", 2)) == 1
                    and event_ids("path_endpoint_roundtrip", 2) ==
                    {r["event"] for r in paths if r["subtype"] == "flow"}),
                repeated_entity_dedup=len(outputs("repeated_path_endpoint", 3)) == 1,
                path_event_pairs=pair_set == {(m["seed_id"], m["match_id"])
                    for o in outputs("repeated_path_endpoint", 4) for m in o["matches"]},
                selected_match_ids=event_ids("pair_endpoint_inspect", 2) == {m for _, m in pair_set},
                selected_seed_ids=event_ids("pair_endpoint_inspect", 3) == {s for s, _ in pair_set},
                match_traverse_ids={r["event_id"] for o in outputs("match_endpoint_traverse", 2)
                                    for r in o["rows"]} == {m for _, m in pair_set},
                missing_identity_authority=rows["restricted_account_endpoint"]["result"]["experiment"]
                    ["sections"][2]["status"] == "DENIED",
                invalid_endpoint=rows["invalid_endpoint_selection"]["result"]["experiment"]
                    ["sections"][1]["status"] == "INVALID_MODEL_OUTPUT",
                scoped_ip_count=outputs("distinct_scoped_ips", 1)[0]["count"] == sets[0]["distinct_identities"],
                path_entity_count=outputs("distinct_path_entities", 2)[0]["count"] == len({
                    r["entity"] for r in paths if r["event"] in {e["id"] for e in events}}),
                distinct_pair_count=outputs("distinct_canonical_pairs", 2)[0]["count"] == len(audit),
                fanout_preserves_partial=(rows["bounded_fanout"]["result"]["status"] == "PARTIAL"
                    and any(o.get("reason") == "OPERATION_BUDGET" for o in outputs("bounded_fanout", 1))
                    and not any(o["complete"] for o in outputs("bounded_fanout", 2))),
            )
        if grounding:
            restricted = outputs("restricted_account_distinct", 2)[0]
            checks.update(
                prompt_parity=all(controls.values()),
                restricted_identity_count_is_observed=(restricted["observed_count"] == 0
                                                       and not restricted["exact"]),
                trusted_time_cannot_widen=event_ids("trusted_bounds", 0) == {r["id"] for r in events},
            )
        after = fingerprint(runtime, contexts)
        assert before == after
    dest = DATA / ("quality02c-grounding.json" if grounding else
                   "quality02b-expressiveness.json" if composable else "quality02a-replay.json")
    dest.write_text(json.dumps(dict(snapshot=before, scripted=rows, oracle=dict(
        event_ids=events, paths=paths, audit_pairs=audit, identity_scope=identity_scope, aggregates=aggregates,
        sets=sets, temporal=temporal, two_hop=two_hop_oracle, total_http=total_http),
        checks=checks, prompt_parity=controls,
        canonical_schema_sha256=hashlib.sha256(json.dumps(
            understanding.SPECIFIC, sort_keys=True, separators=(",", ":")).encode()).hexdigest(),
        payload_bytes={"p0": len(p0.encode()), "p1": len(p1.encode()),
                       "schema": len(json.dumps(understanding.SPECIFIC).encode())},
        reader_two_hop={"status": two_hop.status, "pairs": [
            [r["edge_id"], r["second_edge_id"]] for r in two_hop.data.get("items", [])]},
        queries=queries), indent=2, ensure_ascii=False,
        default=lambda value: value.model_dump(mode="json")), encoding="utf-8")
    assert all(checks.values()), checks
    if grounding:
        (DATA / "quality02c-p0.txt").write_bytes(p0.encode())
        (DATA / "quality02c-p1-rendered.txt").write_bytes(p1.encode())


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--composable", action="store_true")
    parser.add_argument("--grounding", action="store_true")
    args = parser.parse_args()
    main(args.composable or args.grounding, args.grounding)
