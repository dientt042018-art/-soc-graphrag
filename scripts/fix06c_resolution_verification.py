"""FIX.06C acceptance on actual temporary DS.02 pipeline handoff.

Call verify_resolution from the latest verify-fix05e harness before SQLite closes.
No writes to registry, storage or Neo4j. Counts of unique entities are observations,
not target values. Ground truth is loaded only after predictions.
"""

import json
from collections import Counter, defaultdict
from hashlib import sha256
from pathlib import Path

from fix06b_mapping_verification import correlation_view
from kg08r4_correlation import MAPPINGS, Event, evaluate, load_references, predict
from soc_graphrag.modules.knowledge_graph import mapping_v21 as m
from soc_graphrag.modules.knowledge_graph import resolution_v21 as r
from soc_graphrag.modules.knowledge_graph import schema_v21 as s
from soc_graphrag.modules.source_registry.scope import load_scope_plan

EXPECTED_CLASSES = {3002: 87, 4001: 52, 4002: 96, 4003: 22, 2004: 9}


def check(condition, message):
    if not condition:
        raise ValueError(message)


def stable_id(parts):
    return sha256(json.dumps(parts, ensure_ascii=False, separators=(",", ":"),
                             allow_nan=False).encode("utf-8")).hexdigest()


def graph_statistics(event_ids, entities, relationships, sources, producers):
    """Statistics of the in-memory bipartite plan, not persisted Neo4j metrics."""
    parent = {x: x for x in event_ids | set(entities)}
    incident = set()
    entity_events = defaultdict(set)

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for edge in relationships.values():
        incident.add(edge.record_id)
        entity_events[edge.entity_id].add(edge.record_id)
        parent[find(edge.record_id)] = find(edge.entity_id)
    sizes = Counter(find(x) for x in parent)
    return {
        "event_nodes": len(event_ids), "unique_entity_nodes": len(entities),
        "relationships": len(relationships),
        "entity_types": dict(Counter(x.properties["entity_type"] for x in entities.values())),
        "identity_semantics": dict(Counter(x.properties["identity_semantics"] for x in entities.values())),
        "relationship_types": dict(Counter(x.relationship_type for x in relationships.values())),
        "events_without_edges": len(event_ids - incident),
        "shared_entities": sum(len(v) > 1 for v in entity_events.values()),
        "multi_source_id_entities": sum(len({sources[e] for e in v}) > 1 for v in entity_events.values()),
        "multi_producer_entities": sum(len({producers[e] for e in v}) > 1 for v in entity_events.values()),
        "weak_components": len(sizes), "largest_component_nodes": max(sizes.values(), default=0),
    }


def audit_decision(p, payload, decision, entities, edges):
    """Cross-check key serialization and scope against the explicit replay matrix."""
    c = decision.candidate
    check(m.get(payload, c.field_path) == c.observed_value, "occurrence is not traceable to payload")
    supported = (
        c.identity_status == "PENDING_RESOLUTION"
        and p["scope_status"] == "VERIFIED_REPLAY_SCOPE"
        and (c.entity_type == "IPAddress" and c.identity_kind in {"ipv4", "ipv6"}
             or c.entity_type == "Account" and c.identity_kind == "label"
             or c.entity_type == "Domain" and c.identity_kind == "domain" and "sensor_scope" in p
             or c.entity_type == "Device" and c.identity_kind == "hostname"
             and p["source_event_type"] == "ssh_login_accepted"
             and c.relationship_type == "OBSERVED_ON"
             and c.field_path == "/unmapped/openssh_observed_hostname")
    )
    if supported:
        try:
            s.component(c.canonical_value)
        except s.SchemaV21Error:
            supported = False
    check((decision.status == "RESOLVED_OBSERVED_LABEL") == supported,
          "eligible observation was lost or unsupported candidate promoted")
    if decision.status == "FALLBACK_ONLY":
        check(decision.entity_id is None and decision.rel_id is None, "fallback acquired an ID")
        return
    check(decision.status == "RESOLVED_OBSERVED_LABEL" and c.identity_status == "PENDING_RESOLUTION",
          "unexpected resolution status")
    check(p["scope_status"] == "VERIFIED_REPLAY_SCOPE", "resolved without verified replay scope")
    entity = entities[decision.entity_id]
    edge = edges[decision.rel_id]
    ep, rp = entity.properties, edge.properties
    scope_field = {"Account": "account_observation_scope", "Device": "host_scope", "Domain": "sensor_scope",
                   "IPAddress": "sensor_scope" if p["class_uid"] in {2004, 4001, 4003} else "host_scope"}[c.entity_type]
    check(ep["identity_scope"] == p[scope_field] and ep["identity_semantics"] == "OBSERVED_LABEL"
          and ep["identity_value"] == c.canonical_value and ep["entity_type"] == c.entity_type,
          "identity policy mismatch")
    expected_kind = (f"observed_{c.identity_kind}" if c.entity_type == "IPAddress" else
                     {"Account": "observed_username", "Device": "observed_hostname", "Domain": "observed_dns_name"}[c.entity_type])
    check(ep["identity_kind"] == expected_kind, "wrong observed identity kind")
    if c.entity_type == "Device":
        check(p["source_event_type"] == "ssh_login_accepted" and c.field_path == "/unmapped/openssh_observed_hostname"
              and c.relationship_type == "OBSERVED_ON", "invented device")
    eid = stable_id(["entity-v2.1", p["environment_id"], ep["entity_type"], "OBSERVED_LABEL",
                     ep["identity_scope"], ep["identity_kind"], ep["identity_value"]])
    rid = stable_id(["rel-v2.1", p["record_id"], c.relationship_type, c.field_path, eid])
    check(eid == decision.entity_id == ep["entity_id"] == edge.entity_id and rid == decision.rel_id == rp["rel_id"],
          "noncanonical ID")
    check(edge.record_id == p["record_id"] and edge.relationship_type == c.relationship_type
          and rp == dict(rel_id=rid, field_path=c.field_path, observed_value=c.observed_value,
                         identity_semantics="OBSERVED_LABEL", **c.qualifiers), "relationship occurrence changed")
    s.validate_entity(entity.labels, ep)
    s.validate_relationship(edge.relationship_type, p, ep, rp)


def verify_resolution(reader, environment_id, dataset, output, *, repo_root):
    root = Path(repo_root)
    scope_plan = load_scope_plan(root / "resources/source_registry/development-ds02-scopes.json")
    check(scope_plan.environment_id == environment_id, "unexpected DS.02 environment")
    producers_by_source = {assignment.source_id: assignment.producer for assignment in scope_plan.assignments}
    engine = m.GraphMappingEngine(root / "resources/graph_mappings", root / "resources/ocsf/ocsf-1.7.0.compiled.json")
    enabled = r.ScopedIdentityResolver(engine, policy=r.ObservationPolicy.DS02_OBSERVED_LABEL)
    disabled = r.ScopedIdentityResolver(engine)
    cursor = None
    seen_cursors, event_ids, records = set(), set(), set()
    entities, edges, sources, producers = {}, {}, {}, {}
    classes, states, original_states, fallback = Counter(), Counter(), Counter(), Counter()
    raw_views, resolved_views, details = [], [], []
    while True:
        page = reader.read_graph_events(environment_id, limit=50, after_event_id=cursor)
        for item in page.items:
            e, scope = item.handoff.event, item.scope
            check(e.environment_id == environment_id and scope.status == "VERIFIED_REPLAY_SCOPE"
                  and len(scope.evidence) == 1 and len(scope.evidence[0].dataset_record_ids) == 1,
                  "expected checked, unambiguous DS.02 item")
            check(e.source_id in producers_by_source and scope.provenance_sha256 == scope_plan.provenance_sha256,
                  "handoff source or provenance differs from the DS.02 plan")
            record = scope.evidence[0].dataset_record_ids[0]
            event_id = str(e.event_id)
            check(event_id not in event_ids and record not in records, "duplicate event/record")
            event_ids.add(event_id)
            records.add(record)
            plan = enabled.resolve(item)
            baseline = disabled.resolve(item)
            check(not plan.writable and not baseline.writable and not baseline.entities and not baseline.relationships,
                  "disabled policy or write isolation violated")
            check(baseline.policy == r.ObservationPolicy.DISABLED.value
                  and len(baseline.decisions) == len(plan.decisions)
                  and all(d.status == "FALLBACK_ONLY" and d.entity_id is None and d.rel_id is None
                          and d.reason == (d.candidate.reason if d.candidate.identity_status == "FALLBACK_ONLY"
                                           else "OBSERVATION_POLICY_DISABLED") for d in baseline.decisions),
                  "disabled policy changed occurrence coverage or emitted identity")
            check(plan == enabled.resolve(item), "non-deterministic replay")
            check(plan.mapping == baseline.mapping, "resolution changed mapping output")
            p = plan.mapping.event_properties
            payload = json.loads(e.payload_json)
            check(p["record_id"] == event_id and p["payload_sha256"] == e.payload_sha256
                  and not (p.keys() & s.RESERVED_SCOPES), "event identity/authority changed")
            check(tuple(x.candidate for x in plan.decisions) == plan.mapping.candidates,
                  "candidate occurrence lost or reordered")
            local_entities = {x.properties["entity_id"]: x for x in plan.entities}
            local_edges = {x.properties["rel_id"]: x for x in plan.relationships}
            check(len(local_entities) == len(plan.entities) and len(local_edges) == len(plan.relationships),
                  "duplicate ID inside event")
            for decision in plan.decisions:
                audit_decision(p, payload, decision, local_entities, local_edges)
                states[decision.status] += 1
                original_states[decision.candidate.identity_status] += 1
                if decision.status == "FALLBACK_ONLY":
                    fallback[decision.reason] += 1
                check(decision.candidate.identity_status != "FALLBACK_ONLY" or decision.status == "FALLBACK_ONLY",
                      "mapping fallback promoted")
            check({x.rel_id for x in plan.decisions if x.rel_id is not None} == set(local_edges)
                  and {x.entity_id for x in plan.decisions if x.entity_id is not None} == set(local_entities),
                  "unexplained entity or relationship")
            for eid, entity in local_entities.items():
                check(eid not in entities or entities[eid] == entity, "global entity key collision")
                entities[eid] = entity
            for rid, edge in local_edges.items():
                check(rid not in edges, "global relationship ID collision")
                edges[rid] = edge
            classes[p["class_uid"]] += 1
            sources[event_id] = p["source_id"]
            producers[event_id] = producers_by_source[e.source_id]
            args = (record, event_id, str(e.environment_id), MAPPINGS[e.mapping_ref.mapping_id][0])
            scope_args = (scope.status, scope.sensor_scope, scope.host_scope, scope.account_observation_scope)
            raw_views.append(Event(*args, payload, *scope_args))
            resolved_views.append(Event(*args, correlation_view(plan.mapping), *scope_args))
            details.append({"record_id": record, "event_id": event_id, "source_id": p["source_id"],
                            "producer": producers[event_id],
                            "decisions": [{"field_path": d.candidate.field_path, "relationship_type": d.candidate.relationship_type,
                                           "observed_value": d.candidate.observed_value, "canonical_value": d.candidate.canonical_value,
                                           "qualifiers": d.candidate.qualifiers, "status": d.status, "reason": d.reason,
                                           "entity_id": d.entity_id, "rel_id": d.rel_id} for d in plan.decisions]})
        cursor = page.next_after_event_id
        if cursor is None:
            break
        check(cursor not in seen_cursors and bool(page.items), "invalid pagination")
        seen_cursors.add(cursor)
    raw_predictions = predict(raw_views)
    resolved_predictions = predict(resolved_views)
    differences = {
        rule: [{"record_ids": pair, "normalized": outcomes.get(pair), "resolved": resolved_predictions[rule].get(pair)}
               for pair in sorted(outcomes.keys() | resolved_predictions[rule].keys())
               if outcomes.get(pair) != resolved_predictions[rule].get(pair)]
        for rule, outcomes in raw_predictions.items()
    }
    references = load_references(dataset, records)
    rules = evaluate(resolved_predictions, references)
    checks = {"class_counts": classes == EXPECTED_CLASSES,
              "mapping_occurrences_unchanged": original_states == {"PENDING_RESOLUTION": 437, "FALLBACK_ONLY": 24},
              "every_occurrence_accounted_for": sum(states.values()) == sum(original_states.values()),
              "relationship_count_matches_decisions": len(edges) == states["RESOLVED_OBSERVED_LABEL"],
              "all_pair_outcomes_unchanged": raw_predictions == resolved_predictions,
              "pair_count": sum(len(outcomes) for outcomes in raw_predictions.values()) == 3294,
              "EC01": rules["EC.01"]["status"] == "PASS_MS", "EC02": rules["EC.02"]["status"] == "PASS_MS",
              "EC03O": len(rules["EC.03-O"]["recovered"]) == 6 and not rules["EC.03-O"]["additional"],
              "blocked_rules": all(rules[k]["status"] == "BLOCKED" for k in ("EC.03", "EC.04", "EC.05"))}
    result = {"milestone": "FIX.06C", "status": "PASS" if all(checks.values()) else "FAIL",
              "policy": r.ObservationPolicy.DS02_OBSERVED_LABEL.value, "policy_version": r.POLICY_VERSION,
              "checks": checks, "mapping_candidate_states": dict(original_states), "resolution_states": dict(states),
              "fallback_reasons": dict(fallback), "graph_plan_statistics": graph_statistics(event_ids, entities, edges, sources, producers),
              "pair_outcomes_compared": sum(len(outcomes) for outcomes in raw_predictions.values()),
              "pair_outcome_differences": differences,
              "disabled_policy_verified_events": len(event_ids), "deterministic_replay_verified_events": len(event_ids),
              "correlation": rules, "entities": [entities[k].properties for k in sorted(entities)], "details": details,
              "graph_projection_performed": False, "production_policy_activated": False}
    Path(output).write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    check(all(checks.values()), "FIX.06C acceptance failed; inspect report")
    return result
