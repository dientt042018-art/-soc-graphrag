"""Read-only QUALITY.01C oracle and replay. No cloud calls."""
import json

from deepseek_quality01b import DATA, PROJECT_ROOT, Settings, build_request, fingerprint, open_runtime, WorkspaceQuery
from soc_graphrag.infrastructure.llm import StructuredResponse
from soc_graphrag.modules.graphrag.workspace import workspace


def main():
    settings = Settings()
    gold = {r["case_id"]: r["workspace_request"] for r in json.loads(
        (DATA / "simp01b/adjudication.json").read_text(encoding="utf-8-sig"))}
    panel = {r["case_id"]: r for line in (DATA / "quality01c-attempts.jsonl").read_text(
        encoding="utf-8").splitlines() if (r := json.loads(line)).get("arm") == "D"}
    plan, dataset = (PROJECT_ROOT / settings.graphrag_replay_plan if settings.graphrag_replay_plan else None,
                     PROJECT_ROOT / settings.graphrag_replay_dataset if settings.graphrag_replay_dataset else None)
    with open_runtime(settings=settings, replay_plan=plan, replay_dataset=dataset) as runtime:
        requests = {cid: build_request(WorkspaceQuery.model_validate(q), runtime.catalog) for cid, q in gold.items()}
        contexts = {cid: runtime.catalog.resolve(q) for cid, q in requests.items()}
        snapshot = fingerprint(runtime, [contexts[cid] for cid in sorted(contexts)])
        checkpoint = json.loads((DATA / "quality01-checkpoint.json").read_text(encoding="utf-8"))
        assert snapshot["graph_sha256"] == checkpoint["graph"]["sha256"]
        rows = []
        for cid in ("U15", "U26", "U28", "U37"):
            request, ctx = requests[cid], contexts[cid]
            ops = panel[cid]["result"]["experiment"]["operations"]
            captured = {}

            class Replay:
                def generate(self, system, text, schema):
                    body = json.loads(text)
                    captured.update(instruction=len(system.encode()), input=len(text.encode()),
                                    schema=len(json.dumps(schema).encode()),
                                    components={k: len(json.dumps(v, ensure_ascii=False).encode())
                                                for k, v in body.items()})
                    return StructuredResponse(json.dumps({"requests": operations}))

            panel_ip = panel["U15"]["result"]["experiment"]["operations"][0]["ip"]
            alternatives = {
                "U15": [{"operation":"entities","entity":"IPAddress","value":panel_ip},
                        *({"operation":"traverse","seed":0,"role":role,"event":event}
                          for event in ("alert","http_request") for role in ("source_ip","destination_ip"))],
                "U28": [{"operation":"entities","entity":"Account","value":"ait"}],
                "U37": [{"operation":"entities","entity":"Account","value":"ait"},
                        {"operation":"traverse","seed":0,"role":"observed_account","event":"ssh_login_accepted"}],
                "U26": [{"operation":"search","event":"ssh_login_accepted","account":"jhall","status":1},
                        {"operation":"correlate","seed":0,"rule":"ssh_audit"}],
            }
            results = []
            for operations in (ops, alternatives[cid]):
                result = workspace(runtime, request, client=Replay())
                results.append([(o["objective_id"], len(o["facts"]),
                                 [f["count"] for f in o["facts"] if "count" in f],
                                 [f["groups"] for f in o["facts"] if f.get("groups")])
                                for o in result["response"]["objective_results"]])
            env = next(e for e in runtime.catalog.environments if e.id == ctx.environment_id)
            sources = [str(s.id) for s in env.sources if
                       (s.id == ctx.selected_source_id if ctx.selected_source_id
                        else ctx.allow_all_sources or s.id in ctx.allowed_source_ids)]
            scopes = [ctx.selected_scope] if ctx.selected_scope else list(ctx.allowed_scopes)
            start = request.time.start_ms if request.time and request.time.start_ms is not None else 0
            end = request.time.end_ms if request.time and request.time.end_ms is not None else 2**53 - 1
            target = runtime.sync.target
            with target.driver.session(database=target.database, default_access_mode="READ") as session:
                oracle = [dict(row) for row in session.run(
                    """MATCH (e:Event)
                    WHERE e.environment_id=$env AND e.source_id IN $sources
                      AND e.record_time_ms >= $start AND e.record_time_ms <= $end
                      AND any(s IN $scopes WHERE s IN [e.host_scope,e.sensor_scope,e.account_observation_scope])
                    OPTIONAL MATCH (e)-[:HAS_ACCOUNT]->(n:Entity {entity_type:'Account'})
                    WITH e, collect(DISTINCT n) AS accounts
                    RETURN e.source_event_type AS subtype, count(*) AS events,
                           sum(CASE WHEN e.src_ip=$ip OR e.dst_ip=$ip THEN 1 ELSE 0 END) AS matching_ip,
                           sum(CASE WHEN any(n IN accounts WHERE n.identity_value=$name) THEN 1 ELSE 0 END) AS account_link,
                           sum(CASE WHEN any(n IN accounts WHERE n.identity_value=$name AND n.identity_scope IN $scopes)
                                    THEN 1 ELSE 0 END) AS authorized_identity
                    ORDER BY subtype""", env=str(env.id), sources=sources, scopes=scopes,
                    start=start, end=end, ip=ops[0].get("ip", "") if cid == "U15" else "",
                    name="ait" if cid in ("U28","U37") else "jhall")]
                identity = [dict(row) for row in session.run(
                    """MATCH (e:Event)-[r]->(n:Entity {identity_value:$value})
                    WHERE e.environment_id=$env AND n.environment_id=$env AND e.source_id IN $sources
                      AND e.record_time_ms >= $start AND e.record_time_ms <= $end
                      AND any(s IN $scopes WHERE s IN [e.host_scope,e.sensor_scope,e.account_observation_scope])
                      AND n.entity_type=$kind
                    RETURN n.identity_scope IN $scopes AS identity_in_scope, type(r) AS role,
                           e.source_event_type AS subtype, count(DISTINCT n) AS identities,
                           count(DISTINCT e) AS events ORDER BY subtype, role""",
                    env=str(env.id), sources=sources, scopes=scopes, start=start, end=end,
                    value=ops[0].get("ip") if cid == "U15" else ops[0].get("value"),
                    kind="IPAddress" if cid == "U15" else "Account")]
                pairs = []
                if cid == "U26":
                    pairs = [dict(row) for row in session.run(
                        """MATCH (s:Event), (a:Event)
                        WHERE s.environment_id=$env AND a.environment_id=$env
                          AND s.source_id IN $sources AND a.source_id IN $sources
                          AND s.source_event_type='ssh_login_accepted' AND s.account_label=$name
                          AND a.source_event_type IN ['user_auth','user_acct','user_start']
                          AND s.record_time_ms >= $start AND s.record_time_ms <= $end
                          AND a.record_time_ms >= $start AND a.record_time_ms <= $end
                          AND any(x IN $scopes WHERE x IN [s.host_scope,s.sensor_scope,s.account_observation_scope])
                          AND any(x IN $scopes WHERE x IN [a.host_scope,a.sensor_scope,a.account_observation_scope])
                          AND s.host_scope=a.host_scope AND s.account_observation_scope=a.account_observation_scope
                          AND s.sshd_pid > 0 AND s.sshd_pid=a.audit_pid
                          AND s.account_label=a.account_label AND s.src_ip=a.src_ip
                          AND abs(s.record_time_ms-a.record_time_ms) <= 2000
                        RETURN a.source_event_type AS subtype, count(*) AS pairs ORDER BY subtype""",
                        env=str(env.id), sources=sources, scopes=scopes, start=start, end=end, name="jhall")]
            rows.append(dict(case=cid, replay=results, payload_bytes=captured, oracle=oracle,
                             canonical_pairs=pairs, identity=identity))
        (DATA / "quality01c2-offline.json").write_text(json.dumps(rows, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
