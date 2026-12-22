"""Verify INT.10C offline or on the existing pinned Development target."""

import argparse
import base64
import json
import re
import runpy
import subprocess
import sys
from collections import Counter, defaultdict
from hashlib import sha256
from pathlib import Path
from uuid import UUID

from neo4j.exceptions import DriverError, Neo4jError
from soc_graphrag.core.config import PROJECT_ROOT, Settings
from soc_graphrag.infrastructure.neo4j import open_driver
from soc_graphrag.infrastructure.sqlite import SQLiteDatabase
from soc_graphrag.modules.evidence_access import retrieval as evidence
from soc_graphrag.modules.evidence_access.graph import GraphQueryService
from soc_graphrag.modules.knowledge_graph import retrieval_rules_v21 as rules
from soc_graphrag.modules.knowledge_graph.mapping_v21 import GraphMappingEngine
from soc_graphrag.modules.knowledge_graph.retrieval_v21 import _event_view
from soc_graphrag.modules.knowledge_graph.runtime_sync_v21 import RuntimeSyncService
from soc_graphrag.modules.query_understanding.business_evaluation import (
    OracleClient,
    load_corpus,
)
from soc_graphrag.modules.query_understanding.service import QueryUnderstandingService
from soc_graphrag.modules.retrieval_execution import RetrievalExecutor
from soc_graphrag.modules.retrieval_planning import RetrievalPlanner
from soc_graphrag.modules.source_registry.scope import load_scope_plan

SCRIPTS = Path(__file__).resolve().parent
PLANNING = runpy.run_path(str(SCRIPTS / "verify-int10b-retrieval-planning.py"))
RETRIEVAL = runpy.run_path(str(SCRIPTS / "verify-int09c-evidence-retrieval.py"))
GRAPH_QUERY = runpy.run_path(str(SCRIPTS / "verify-int09b-graph-query.py"))
SCOPE_FIELDS = ("host_scope", "sensor_scope", "account_observation_scope")


def filtered(props, filters):
    """Select independently from the benchmark inventory, without executing a plan."""
    for attr in ("class_uid", "source_event_type", "source_id", "status_id"):
        criterion = getattr(filters, attr)
        if criterion is not None and props.get(attr) != criterion:
            return False
    timestamp = props.get("record_time_ms")
    return (
        (not filters.source_ids or props["source_id"] in filters.source_ids)
        and (not filters.scopes or any(props.get(k) in filters.scopes for k in SCOPE_FIELDS))
        and (
            filters.start_ms is None
            or timestamp is not None
            and timestamp >= filters.start_ms
        )
        and (
            filters.end_ms is None
            or timestamp is not None
            and timestamp <= filters.end_ms
        )
        and (
            filters.scope is None
            or any(props.get(k) == filters.scope for k in SCOPE_FIELDS)
        )
        and (
            filters.observed_ip is None
            or filters.observed_ip in props.get("observed_ips", ())
        )
        and (
            filters.observed_account is None
            or filters.observed_account in props.get("observed_account_labels", ())
        )
    )


class Benchmark:
    def __init__(self, service, baseline):
        graph = baseline["graph"]
        self.service = service
        # Correlation rules need the original projected occurrences on findings.
        # INT.09C deliberately omits them from the paginated Event summaries.
        rows = GRAPH_QUERY["all_pages"](
            service.graph.events, max_rows=len(baseline["record_ids"])
        )
        self.events = {row["props"]["record_id"]: row for row in rows}
        fingerprint = {
            rid: row["props"]["projection_fingerprint"]
            for rid, row in self.events.items()
        }
        if (
            len(self.events) != len(rows)
            or set(self.events) != set(baseline["record_ids"].values())
            or fingerprint != graph["fingerprints"]
        ):
            raise RuntimeError("EVENT_BASELINE_DRIFT")
        self.entities = set(graph["entity_ids"])
        self.details = {}
        self.entity_rows = {}
        self.adjacency = defaultdict(set)
        self.views = {rid: _event_view(row) for rid, row in self.events.items()}
        self.raw_checked = set()
        relationships = set()
        for rid in self.events:
            detail = service.retrieve(evidence.GetEvent(rid))
            if detail.status != "FOUND" or not detail.metadata["complete"]:
                raise RuntimeError("DETAIL_INVENTORY_UNAVAILABLE")
            self.details[rid] = detail
            for row in detail.data["entities"]:
                self.entity_rows[row["props"]["entity_id"]] = row["props"]
            for edge in detail.data["relationships"]:
                self.adjacency[edge["entity_id"], None].add(rid)
                self.adjacency[edge["entity_id"], edge["type"]].add(rid)
                relationships.add(edge["props"]["rel_id"])
            source = self.events[rid]["props"]["source_id"]
            if source not in self.raw_checked:
                self.verify_raw(rid)
                self.raw_checked.add(source)
        if self.entity_rows.keys() != self.entities or relationships != set(
            graph["relationship_ids"]
        ):
            raise RuntimeError("ENTITY_OR_EDGE_BASELINE_DRIFT")

    def verify_raw(self, rid):
        inspect = self.service.retrieve(evidence.InspectEvidence(rid, raw_ordinal=0))
        if inspect.status != "FOUND":
            raise RuntimeError("RAW_STORAGE_SAMPLE_UNAVAILABLE")
        raw = inspect.data["raw"]
        pin = self.details[rid].provenance[rid]["raw_references"][0]
        if (
            raw["raw_record_id"] != pin["raw_record_id"]
            or sha256(base64.b64decode(raw["payload"], validate=True)).hexdigest()
            != pin["payload_sha256"]
        ):
            raise RuntimeError("RAW_STORAGE_SAMPLE_MISMATCH")

    def compare(self, plan, execution):
        results = {}
        expected_bindings = {}
        for step, actual, observation in zip(
            plan.steps, execution.objectives, execution.steps, strict=True
        ):
            p = step.parameters
            upstream = (
                expected_bindings[step.dependencies[0]] if step.dependencies else set()
            )
            selected, pairs, ready = set(), set(), actual.status == "COMPLETE"
            refs = {(ref.kind, ref.key) for ref in actual.evidence}
            found_events = {key for kind, key in refs if kind == "events"}
            found_entities = {key for kind, key in refs if kind == "entities"}
            if step.operation in {"FindEvents", "AggregateEvents", "ExpandEntity"}:
                candidates = self.events.keys()
                if step.operation == "ExpandEntity" or getattr(p, "entity_id", None):
                    candidates = set().union(
                        *(
                            self.adjacency[eid, p.role]
                            for eid in (upstream or {p.entity_id})
                        )
                    )
                selected = {
                    rid
                    for rid in candidates
                    if filtered(self.events[rid]["props"], p.filters)
                }
                if step.operation == "ExpandEntity":
                    selected = {
                        rid
                        for rid in selected
                        if any(
                            rid in self.adjacency[eid, p.role]
                            and (
                                not upstream
                                or self.entity_rows[eid]["identity_scope"]
                                in {
                                    self.events[rid]["props"].get(k)
                                    for k in SCOPE_FIELDS
                                }
                            )
                            for eid in (upstream or {p.entity_id})
                        )
                    }
                if actual.output == "EXISTS":
                    ready &= (
                        actual.exists == ("TRUE" if selected else "FALSE")
                        and found_events <= selected
                        and bool(found_events) == bool(selected)
                    )
                elif step.operation == "AggregateEvents":
                    ready &= actual.exact_count == len(selected)
                    if p.group_by:
                        agg = execution.evidence_set.aggregations.get(step.step_id, {})
                        ready &= {
                            g["value"]: g["count"] for g in agg.get("groups", ())
                        } == Counter(
                            self.events[rid]["props"].get(p.group_by)
                            for rid in selected
                        )
                else:
                    ready &= found_events == selected
            elif step.operation == "FindEntities":
                selected = {
                    eid
                    for eid, props in self.entity_rows.items()
                    if props["entity_type"] == p.entity_type
                    and (p.value is None or props["identity_value"] == p.value)
                    and (not p.scopes or props["identity_scope"] in p.scopes)
                }
                ready &= found_entities == selected
            elif step.operation == "CorrelateEvent":
                compare = (
                    rules.compare_ssh_audit
                    if p.rule == "EC.03-O"
                    else rules.compare_flow
                )
                outcome = (
                    "OBSERVATION_CANDIDATE"
                    if p.rule == "EC.03-O"
                    else "IDENTIFIER_MATCH_MS"
                )
                pairs = {
                    (rid, other)
                    for rid in upstream
                    for other, view in self.views.items()
                    if compare(self.views[rid], view) == outcome
                }
                matches = {
                    (v["seed_record_id"], v["matched_record_id"])
                    for kind, key in refs
                    if kind == "correlations"
                    for v in (execution.evidence_set.correlations[key],)
                }
                checked = {
                    seed.record_id
                    for seed in observation.correlation_seeds
                    if seed.complete
                }
                ready &= matches == pairs and checked == upstream
            else:
                selected = (
                    upstream
                    if step.dependencies
                    else ({p.record_id} & self.events.keys())
                )
                details = [self.details[rid] for rid in selected]
                edges = {
                    edge["props"]["rel_id"]
                    for b in details
                    for edge in b.data["relationships"]
                }
                scope = None
                if step.output == "OBSERVATIONS" and step.dependencies:
                    scope = p.seed_filter.scope or plan.context.selected_scope
                    if scope is None and len(plan.context.allowed_scopes) == 1:
                        scope = plan.context.allowed_scopes[0]
                ready &= observation.observation_scope == (scope if selected else None)
                if scope is not None:
                    # The independent full-detail inventory proves identity scope via
                    # the referenced Entity. The scoped executor returns no edges.
                    edges = set()
                ready &= found_events == selected and edges == {
                    key for kind, key in refs if kind == "relationships"
                }
                detail_rows = {
                    json.dumps(row, sort_keys=True)
                    for b in details
                    for row in b.data["observations"]
                    if scope is None
                    or self.entity_rows.get(
                        row["observation"].get("entity_id"), {}
                    ).get("identity_scope")
                    == scope
                }
                ready &= detail_rows == {
                    json.dumps(execution.evidence_set.observations[key], sort_keys=True)
                    for kind, key in refs
                    if kind == "observations"
                }
                if step.operation == "InspectEvidence":
                    ready &= selected == {
                        key for kind, key in refs if kind == "normalized"
                    }
            expected_bindings[step.step_id] = selected
            results[step.objective_id] = {
                "matches": bool(ready),
                "status": actual.status,
                "expected_members": len(selected),
                "expected_pairs": len(pairs),
                "diagnostics": observation.diagnostics,
            }
        return results


def live(args):
    settings = Settings()
    if (
        settings.sqlite_database != args.expect_database.resolve()
        or not settings.sqlite_database.is_file()
    ):
        return {
            "outcome": "BLOCKED",
            "reason": "SQLITE_PATH_MISMATCH_OR_UNAVAILABLE",
            "cases_executed": 0,
        }
    try:
        with open_driver(settings) as driver:
            try:
                driver.verify_connectivity()
            except (DriverError, Neo4jError, OSError) as exc:
                return {
                    "outcome": "BLOCKED",
                    "reason": "NEO4J_CONNECTION_UNAVAILABLE",
                    "exception_class": type(exc).__name__,
                    "cases_executed": 0,
                }
            return benchmark_on_target(args, settings, driver)
    except (DriverError, Neo4jError, OSError, RuntimeError, ValueError) as exc:
        return {
            "outcome": "BLOCKED",
            "reason": "RUNTIME_PREFLIGHT_OR_READBACK_UNVERIFIED",
            "exception_class": type(exc).__name__,
            "cases_executed": None,
        }


def benchmark_on_target(args, settings, driver):
    raw = args.baseline.read_bytes()
    if sha256(raw).hexdigest() != RETRIEVAL["BASELINE_SHA256"]:
        raise RuntimeError("ACCEPTED_GRAPH_BASELINE_DIGEST_MISMATCH")
    baseline = json.loads(raw)
    scope = load_scope_plan(args.replay_plan)
    engine = GraphMappingEngine(
        PROJECT_ROOT / "resources/graph_mappings",
        PROJECT_ROOT / "resources/ocsf/ocsf-1.7.0.compiled.json",
    )
    db = SQLiteDatabase(settings.sqlite_database)
    target_id = UUID(baseline["target_id"])
    runtime = RuntimeSyncService(
        db,
        driver,
        "neo4j",
        baseline["database_id"],
        engine,
        replay_plan=scope,
        replay_dataset=args.replay_dataset,
    )
    if runtime.artifacts.reference.sha256 != RETRIEVAL["POLICY_SHA256"]:
        raise RuntimeError("RUNTIME_POLICY_MISMATCH")
    state = RETRIEVAL["state"]
    before, audit = state(db), runtime.verify_target(target_id)
    if audit.confirmed != audit.present or audit.pending or audit.findings:
        raise RuntimeError("TARGET_NOT_CONSISTENT_OR_NOT_ACKED")
    service = evidence.EvidenceRetrievalService(
        GraphQueryService(runtime, target_id, scope.environment_id)
    )
    benchmark = Benchmark(service, baseline)
    planner, executor = RetrievalPlanner(), RetrievalExecutor(service)
    rows = []
    for case in load_corpus(PLANNING["FIXTURE"]).cases:
        context = case.request.context
        if (
            context.graph_target_id != target_id
            or context.environment_id != scope.environment_id
        ):
            raise RuntimeError("CORPUS_TARGET_MISMATCH")
        query = QueryUnderstandingService(
            OracleClient(case.oracle.model_dump_json())
        ).understand(case.request)
        plan = planner.plan(query)
        if case.case_id in PLANNING["BUSINESS_LIMITS"]:
            rows.append(
                {
                    "case_id": case.case_id,
                    "status": "KNOWN_CONTRACT_LIMIT",
                    "reason": PLANNING["BUSINESS_LIMITS"][case.case_id],
                }
            )
        elif case.oracle.status != "READY" or plan.status != "READY":
            passed = plan.status == "BLOCKED" and plan.reason == case.oracle.reason
            rows.append(
                {
                    "case_id": case.case_id,
                    "status": "EXPECTED_BLOCK" if passed else "FAIL",
                    "reason": plan.reason,
                }
            )
        else:
            result = executor.execute(plan.plan, query)
            objectives = (
                benchmark.compare(plan.plan, result) if result.objectives else {}
            )
            passed = bool(objectives) and all(v["matches"] for v in objectives.values())
            rows.append(
                {
                    "case_id": case.case_id,
                    "status": "PASS" if passed else "FAIL",
                    "execution": result.status,
                    "tool_calls": result.budget.tool_calls,
                    "objectives": objectives,
                    "diagnostics": result.diagnostics,
                }
            )
    after_audit = runtime.verify_target(target_id)
    preserved = before == state(db) and after_audit == audit
    statuses = dict(Counter(row["status"] for row in rows))
    return {
        "outcome": "PASS"
        if preserved
        and statuses == {"PASS": 41, "EXPECTED_BLOCK": 8, "KNOWN_CONTRACT_LIMIT": 1}
        else "FAIL",
        "cases_executed": sum("tool_calls" in row for row in rows),
        "case_statuses": statuses,
        "state_preserved": preserved,
        "session_snapshot": False,
        "raw_sampled_sources": len(benchmark.raw_checked),
        "cases": rows,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", type=Path)
    parser.add_argument("--runtime", action="store_true")
    for option in ("expect-database", "baseline", "replay-plan", "replay-dataset"):
        parser.add_argument(f"--{option}", type=Path)
    args = parser.parse_args()
    if args.runtime and not all(
        (args.expect_database, args.baseline, args.replay_plan, args.replay_dataset)
    ):
        parser.error(
            "--runtime requires explicit database, baseline, replay plan and dataset paths"
        )
    offline = PLANNING["verify"]()
    offline.pop("cases")
    tests = subprocess.run(
        [
            sys.executable,
            "-B",
            "-m",
            "pytest",
            "backend/tests/test_int10c_retrieval_execution.py",
            "-q",
            "--tb=no",
        ],
        cwd=PROJECT_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    passed = re.search(r"(\d+) passed", tests.stdout)
    integration = {
        "outcome": "PASS" if tests.returncode == 0 and passed else "FAIL",
        "passed": int(passed[1]) if passed else 0,
        "pytest_exit": tests.returncode,
    }
    offline_ok = offline["outcome"] == integration["outcome"] == "PASS"
    runtime = live(args) if args.runtime and offline_ok else {"outcome": "NOT_RUN"}
    report = {
        "offline_corpus": offline,
        "offline_executor": integration,
        "runtime": runtime,
        "llm_calls": 0,
    }
    output = json.dumps(report, indent=2) + "\n"
    if args.json:
        args.json.write_text(output, encoding="utf-8", newline="\n")
    else:
        print(output, end="")
    return 0 if offline_ok and runtime["outcome"] in {"NOT_RUN", "PASS"} else 2


if __name__ == "__main__":
    raise SystemExit(main())
