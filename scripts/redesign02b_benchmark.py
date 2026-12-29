import json
from dataclasses import replace
from pathlib import Path
from time import perf_counter

from neo4j import unit_of_work
from neo4j.exceptions import Neo4jError
from redesign02b_retrieval import (
    Aggregate,
    Authority,
    Correlate,
    EntitySearch,
    Inspect,
    Retrieval,
    Search,
    Traverse,
)
from soc_graphrag.api.graphrag import workspace_runtime
from soc_graphrag.core.config import Settings
from soc_graphrag.modules.graph_retrieval.graph import EventFilter
from soc_graphrag.modules.graphrag.runtime import open_runtime

root = Path("data/simp01b")
cases = {r["case_id"]: r for r in json.loads((root / "adjudication.json").read_text(encoding="utf-8-sig"))}
ground = json.loads((root / "ground-truth.json").read_text(encoding="utf-8-sig"))["cases"]
canonical = json.loads((root / "canonical-cross-check.json").read_text(encoding="utf-8-sig"))
report = {}
ip = "172.19.131.174"


def event(kind=None, **filters):
    return Search(EventFilter(source_event_type=kind, **filters))


def summarize(result):
    return {"status": result.status, "limitation": result.limitation, "data": result.data}


with workspace_runtime(Settings(), open_runtime) as runtime:
    audit = runtime.sync.verify_target(runtime.catalog.target_id)
    assert audit.confirmed == audit.present == 266 and not audit.findings and not audit.pending
    with runtime.sync.target.driver.session(database="neo4j", default_access_mode="READ") as session:
        report["relationships"] = session.execute_read(lambda tx: tx.run(
            "MATCH (a)-[r]->(b) RETURN labels(a) AS source, type(r) AS role, "
            "labels(b) AS target, count(*) AS count ORDER BY role,source,target"
        ).data())
    for cid in ["U01", "U05", "U06", "U10", "U11", "U16", "U19", "U20", "U23", "U28", "U30", "U32", "U33", "U40", "U44"]:
        row = cases[cid]
        ctx = row["effective_context"]
        expected = ground[cid]["expected"]
        time = row["effective_time"] or {}
        selected_source = ctx.get("selected_source_id")
        selected_scope = ctx.get("selected_scope")
        authority = Authority(
            ctx["graph_target_id"], ctx["environment_id"],
            (selected_source,) if selected_source else tuple(ctx.get("allowed_source_ids") or
                (str(source.id) for source in next(env.sources for env in runtime.catalog.environments if str(env.id) == ctx["environment_id"]))),
            (selected_scope,) if selected_scope else tuple(ctx["allowed_scopes"]),
            time.get("start_ms") or 0, time.get("end_ms") or 2**53 - 1,
        )
        reader = Retrieval(runtime.sync, authority)
        ops = {
            "U01": [Aggregate(EventFilter(source_event_type="alert"))],
            "U05": [event("http_request", observed_ip=ip)],
            "U06": [event("alert", observed_ip=ip)],
            "U10": [Aggregate(EventFilter(), group_by="source_event_type")],
            "U11": [Aggregate(EventFilter(source_event_type="http_request", observed_ip="192.0.2.42"), exists=True)],
            "U16": [event("http_request"), event(class_uid=3002)],
            "U19": [event("dns")],
            "U20": [event("alert", observed_ip=ip)],
            "U23": [event("ssh_login_accepted", observed_account="jhall")],
            "U28": [EntitySearch("Account", "ait")],
            "U30": [Aggregate(EventFilter(source_event_type="user_acct", status_id=1))],
            "U32": [event("ssh_login_accepted")],
            "U33": [event("ssh_login_accepted", observed_account="jhall")],
            "U40": [EntitySearch("Account", "jhall"), event("ssh_login_accepted", observed_account="jhall")],
            "U44": [event(class_uid=3002, observed_account="jhall")],
        }[cid]
        started = perf_counter()
        results = [reader.run(op) for op in ops]
        direct_metrics = {"seconds": perf_counter() - started, "reads": reader.reads.copy()}
        rule = {"U06": "EC.01", "U19": "EC.02", "U20": "EC.01",
                "U32": "EC.03-O", "U33": "EC.03-O"}.get(cid)
        if rule:
            results += [reader.run(Correlate(item["props"]["record_id"], rule))
                        for item in results[0].data.get("items", [])]
        if cid == "U23":
            for item in results[0].data.get("items", []):
                results.append(reader.run(Traverse(item["props"]["record_id"], "out", "HAS_ACCOUNT")))
        if cid == "U05" and results[0].data.get("items"):
            seed = results[0].data["items"][0]["props"]["record_id"]
            report["held_out"] = {
                "traverse": summarize(reader.run(Traverse(seed, "out", "SOURCE_IP", "SOURCE_IP", 2))),
                "truncated": summarize(reader.run(replace(ops[0], limit=1))),
                "page": summarize(reader.run(replace(ops[0], limit=1, offset=1))),
                "aggregate_full": summarize(reader.run(Aggregate(ops[0].filters))),
                "inspect": summarize(reader.run(Inspect(seed))),
                "denied": summarize(Retrieval(runtime.sync, replace(authority, start_ms=0, end_ms=0)).run(Inspect(seed))),
                "cross_time_traverse": summarize(Retrieval(
                    runtime.sync, replace(authority, end_ms=results[0].data["items"][0]["props"]["record_time_ms"])
                ).run(Traverse(seed, "out", "SOURCE_IP", "SOURCE_IP"))),
                "unsupported_rule": summarize(reader.run(Correlate(seed, "unknown"))),
                "invalid_correlation_seed": summarize(reader.run(Correlate(seed, "EC.01"))),
                "deadline": summarize(Retrieval(runtime.sync, authority, seconds=0).run(Inspect(seed))),
                "read_budget": summarize(Retrieval(runtime.sync, authority, max_reads=1).run(Aggregate(ops[0].filters))),
                "budget": summarize(Retrieval(runtime.sync, authority, calls=0).run(Inspect(seed))),
            }
        report[cid] = {"expected": expected, "canonical": canonical.get(cid),
                       "actual": [summarize(result) for result in results]}
        actual_pairs = sorted([
            [result.data["seed"]["props"]["record_id"], item["event"]["props"]["record_id"]]
            for result in results if isinstance(result.operation, Correlate)
            for item in result.data.get("matches", [])
        ])
        actual_events = sorted([
            [item["props"]["record_id"], item["props"]["record_time_ms"]]
            for item in results[0].data.get("items", []) if "record_id" in item["props"]
        ])
        report[cid]["direct_metrics"] = direct_metrics
        checks = report[cid]["checks"] = {}
        if cid == "U16":
            checks["event_sets_exact"] = all(
                {item["props"]["record_id"] for item in result.data.get("items", [])}
                == {item["id"] for item in expected["candidate_evidence"]
                    if (item["kind"] == "http_request") == is_http}
                for result, is_http in zip(results, (True, False), strict=True)
            )
        if cid == "U23":
            checks["edge_endpoints_exact"] = sorted(
                [path["event_id"], path["entity_id"]] for result in results[1:]
                for path in result.data.get("items", [])
            ) == sorted(
                [item["id"], link["id"]] for item in expected["candidate_evidence"]
                for link in item["links"] if link["role"] == "HAS_ACCOUNT"
            )
        if canonical.get(cid, {}).get("pairs") is not None:
            checks["canonical_pairs_exact"] = actual_pairs == sorted(pair[:2] for pair in canonical[cid]["pairs"])
        if cid == "U23":
            with runtime.sync.target.driver.session(database="neo4j", default_access_mode="READ") as session:
                reference = session.execute_read(lambda tx, expected=expected, authority=authority: tx.run(
                    "MATCH (e:Event)-[r:HAS_ACCOUNT]->(n:Account) "
                    "WHERE e.record_id IN $ids AND e.environment_id=$env AND n.environment_id=$env "
                    "RETURN e.record_id AS event_id,n.entity_id AS entity_id,r.rel_id AS edge_id,"
                    "type(r) AS role ORDER BY edge_id",
                    ids=[item["id"] for item in expected["candidate_evidence"]],
                    env=authority.environment,
                ).data())
            actual = [{key: path[key] for key in ("event_id", "entity_id", "edge_id", "role")}
                      for result in results[1:] for path in result.data.get("items", [])]
            checks["directed_edges_exact"] = sorted(actual, key=lambda row: row["edge_id"]) == reference
            report[cid]["reference_edges"] = reference
        if cid in ("U05", "U44"):
            checks["event_ids_and_times_exact"] = actual_events == sorted(
                [item["id"], item["time"]] for item in expected["candidate_evidence"]
            )
        if cid in ("U01", "U10", "U30"):
            checks["count_exact"] = results[0].data.get("count") == sum(expected["candidate_counts"].values())
        if cid == "U11":
            checks["negative_exists"] = results[0].status == "EMPTY" and results[0].data.get("exists") is False
        if cid in ("U28", "U40"):
            with runtime.sync.target.driver.session(database="neo4j", default_access_mode="READ") as session:
                identity_query = (
                    "MATCH (e:Event)-[:HAS_ACCOUNT]->(n:Account) "
                    "WHERE n.environment_id=$env AND e.environment_id=$env "
                    "AND n.identity_value=$name AND n.identity_scope IN $scopes "
                    "AND e.source_id IN $sources AND e.record_time_ms >= $lo AND e.record_time_ms <= $hi "
                    "AND any(scope IN $scopes WHERE scope IN [e.host_scope,e.sensor_scope,e.account_observation_scope]) "
                    "RETURN DISTINCT n.entity_id AS id,n.identity_scope AS scope ORDER BY id"
                )
                rows = session.run(identity_query, env=authority.environment, name=ops[0].value,
                                   scopes=list(authority.scopes), sources=list(authority.sources),
                                   lo=authority.start_ms, hi=authority.end_ms).data()
            actual = [{"id": item["props"]["entity_id"], "scope": item["props"]["identity_scope"]}
                      for item in results[0].data.get("items", [])]
            checks["identities_exact"] = actual == rows
            checks["identity_scopes_distinct"] = len({item["scope"] for item in actual}) == len(actual)
            report[cid]["reference_identities"] = rows
            if cid == "U40":
                checks["ssh_ids_exact"] = sorted(
                    item["props"]["record_id"] for item in results[1].data.get("items", [])
                ) == sorted(item["id"] for item in expected["candidate_evidence"]
                            if item["kind"] == "ssh_login_accepted")
        if cid == "U44":
            reference = {item["id"]: item for item in expected["candidate_evidence"]}
            fields = {"src_ip": "src", "dst_ip": "dst", "status_id": "status",
                      "account_label": "account", "http_method": "method", "request_path": "path"}
            checks["exact_missing_fields"] = all(
                (key not in item["props"]) == (reference[item["props"]["record_id"]][field] is None)
                for item in results[0].data.get("items", []) for key, field in fields.items()
            )
        if cid == "U06":
            seed = results[0].data["items"][0]["props"]["record_id"]
            limited_reader = Retrieval(runtime.sync, authority)
            limited_reader.max_candidates = 0
            limited = limited_reader.run(Correlate(seed, "EC.01"))
            report[cid]["candidate_budget"] = summarize(limited)
            checks["candidate_budget_unchecked"] = (
                limited.status == "PARTIAL" and limited.data.get("seed_coverage") == "UNCHECKED"
            )
        if cid == "U05":
            seed = results[0].data["items"][0]["props"]["record_id"]
            other_sources = tuple(str(source.id) for env in runtime.catalog.environments
                                  if str(env.id) == authority.environment for source in env.sources
                                  if str(source.id) not in authority.sources)
            if other_sources:
                restricted = Retrieval(runtime.sync, replace(authority, sources=other_sources))
                report["held_out"]["cross_source_seed"] = summarize(restricted.run(Inspect(seed)))
                report["held_out"]["cross_source_path"] = summarize(
                    restricted.run(Traverse(seed, "out", "SOURCE_IP", "SOURCE_IP"))
                )
        if cid in ("U19", "U20"):
            checks["seed_coverage_exact"] = (
                len(results[1:]) == len(results[0].data["items"])
                and all(result.complete and result.data.get("seed_coverage") == "MATCHED" for result in results[1:])
            )
        if cid in ("U05", "U19", "U40"):
            graph_role = {"U05": "SOURCE_IP", "U19": "QUERIES_DOMAIN", "U40": "HAS_ACCOUNT"}[cid]
            seeds = results[1 if cid == "U40" else 0].data.get("items", [])
            composition = []
            for seed_row in seeds:
                seed = seed_row["props"]["record_id"]
                first = reader.run(Traverse(seed, "out", graph_role, limit=1))
                paths = first.data.get("items", [])
                if not paths:
                    continue
                entity_id = paths[0]["entity_id"]
                second = reader.run(Traverse(entity_id, "in", graph_role, limit=2))
                with runtime.sync.target.driver.session(database="neo4j", default_access_mode="READ") as session:
                    oracle = session.run(
                        "MATCH (a:Event)-[r]->(n:Entity) MATCH (n)<-[s]-(b:Event) "
                        "WHERE a.record_id=$seed AND n.entity_id=$entity AND type(r)=$role AND type(s)=$role "
                        "AND a.environment_id=$env AND b.environment_id=$env AND n.environment_id=$env "
                        "AND n.identity_scope IN $scopes "
                        "AND b.source_id IN $sources AND b.record_time_ms >= $lo AND b.record_time_ms <= $hi "
                        "AND any(scope IN $scopes WHERE scope IN [b.host_scope,b.sensor_scope,b.account_observation_scope]) "
                        "RETURN a.record_id AS seed,r.rel_id AS first_edge,n.entity_id AS entity,"
                        "b.record_id AS destination,s.rel_id AS second_edge ORDER BY second_edge LIMIT 3",
                        seed=seed, entity=entity_id, role=graph_role, env=authority.environment,
                        scopes=list(authority.scopes), sources=list(authority.sources),
                        lo=authority.start_ms, hi=authority.end_ms,
                    ).data()
                fields = ("seed", "first_edge", "entity", "destination", "second_edge")
                actual = [(seed, paths[0]["edge_id"], entity_id, path["event_id"], path["edge_id"])
                          for path in second.data.get("items", [])]
                composition.append({
                    "role": graph_role, "first": summarize(first), "second": summarize(second),
                    "oracle": oracle,
                    "exact_order_and_ids": actual == [tuple(row[key] for key in fields) for row in oracle[:2]],
                    "unique_paths": len(actual) == len(set(actual)),
                    "complete": first.complete and second.complete,
                    "second_page_status_matches_oracle": second.complete == (len(oracle) <= 2),
                })
                break
            report[cid]["composition"] = composition
        if cid == "U05":
            report["held_out"]["exists_budget"] = summarize(Retrieval(
                runtime.sync, authority, max_reads=1
            ).run(Aggregate(ops[0].filters, exists=True)))
            with runtime.sync.target.driver.session(database="neo4j", default_access_mode="READ") as session:
                @unit_of_work(timeout=0.05)
                def bounded_query(tx):
                    tx.run("UNWIND range(1,100000000) AS i RETURN sum(i*i % 97)").consume()

                try:
                    session.execute_read(bounded_query)
                except Neo4jError as exc:
                    report["server_timeout"] = {"code": exc.code}
                else:
                    report["server_timeout"] = {"code": None}
        print(cid, [(r.status, r.data.get("count", len(r.data.get("items", r.data.get("matches", []))))) for r in results], flush=True)
        Path("data/redesign02d-results.json").write_text(json.dumps(report, ensure_ascii=False, default=str), encoding="utf-8")
