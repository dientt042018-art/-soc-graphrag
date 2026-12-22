"""Check INT.10D offline and optionally against the existing Development target."""

import argparse
import json
import re
import runpy
import subprocess
import sys
from hashlib import sha256
from pathlib import Path
from uuid import UUID

from neo4j.exceptions import DriverError, Neo4jError
from soc_graphrag.core.config import PROJECT_ROOT, Settings
from soc_graphrag.infrastructure.neo4j import open_driver
from soc_graphrag.infrastructure.sqlite import SQLiteDatabase
from soc_graphrag.modules.evidence_access.graph import GraphQueryService
from soc_graphrag.modules.evidence_access.retrieval import EvidenceRetrievalService
from soc_graphrag.modules.evidence_reasoning import InvestigationOrchestrator
from soc_graphrag.modules.evidence_reasoning.hypothesis_generation import (
    HypothesisGenerationService,
)
from soc_graphrag.modules.knowledge_graph.mapping_v21 import GraphMappingEngine
from soc_graphrag.modules.knowledge_graph.runtime_sync_v21 import RuntimeSyncService
from soc_graphrag.modules.query_understanding.business_evaluation import OracleClient
from soc_graphrag.modules.query_understanding.models import (
    Constraints,
    Interpretation,
    LiteralSubject,
    Mode,
    Objective,
    Output,
    QueryRequest,
    TrustedContext,
)
from soc_graphrag.modules.query_understanding.service import QueryUnderstandingService
from soc_graphrag.modules.response_generation.context_builder import build_context
from soc_graphrag.modules.source_registry.scope import load_scope_plan

INT09C = runpy.run_path(
    str(Path(__file__).with_name("verify-int09c-evidence-retrieval.py"))
)


def case(service, scope, subject, question, event_type):
    request = QueryRequest(
        question=question,
        context=TrustedContext(
            mode=Mode.INVESTIGATION,
            environment_id=UUID(service.context["environment_id"]),
            graph_target_id=UUID(service.context["target_id"]),
            allow_all_sources=True,
            selected_scope=scope,
            allowed_scopes=(scope,),
        ),
    )
    initial = Objective(
        objective_id="survey",
        goal="Retrieve relevant events",
        subjects=(subject,),
        constraints=Constraints(source_event_type=event_type),
        depends_on=(),
        expected_output=Output.EVENTS,
    )
    draft = Interpretation(status="READY", objectives=(initial,))
    understand = QueryUnderstandingService(
        OracleClient(draft.model_dump_json())
    ).understand
    generator = HypothesisGenerationService(
        OracleClient('{"hypotheses":[]}'),
        project=build_context,
        cloud_approved=True,
    )
    result = InvestigationOrchestrator(
        understand, service, generate_hypotheses=generator.generate
    ).run(request)
    stages = {
        stage.number: stage for stage in result.stages if stage.execution is not None
    }
    refs = [
        ref
        for a in result.assessments
        for ref in (*a.supporting_evidence, *a.contradicting_evidence)
    ]
    if any(
        ref.stage not in stages
        or ref.key not in getattr(stages[ref.stage].execution.evidence_set, ref.kind)
        for ref in refs
    ):
        raise RuntimeError("UNRESOLVED_REASONING_REFERENCE")
    return {
        "status": result.status,
        "playbook": result.playbook,
        "tool_calls": result.tool_calls,
        "hypothesis_mock_calls": result.additional_llm_calls,
        "stages": [
            {
                "number": s.number,
                "status": s.execution.status,
                "events": len(s.execution.evidence_set.events),
                "event_types": sorted(
                    {
                        row["props"]["source_event_type"]
                        for row in s.execution.evidence_set.events.values()
                    }
                ),
                "diagnostics": s.diagnostics,
            }
            for s in stages.values()
        ],
        "assessments": [
            {
                "hypothesis": a.hypothesis_id,
                "activation": a.activation_reason,
                "status": a.status,
                "conditions": [c.model_dump() for c in a.conditions],
                "citations": len(a.supporting_evidence),
                "missing_evidence": a.missing_evidence,
                "retrieval_coverage": a.retrieval_coverage,
            }
            for a in result.assessments
        ],
        "diagnostics": result.diagnostics,
    }


def against_target(args, settings, driver):
    raw = args.baseline.read_bytes()
    if sha256(raw).hexdigest() != INT09C["BASELINE_SHA256"]:
        raise RuntimeError("PINNED_BASELINE_MISMATCH")
    baseline = json.loads(raw)
    scope = load_scope_plan(args.replay_plan)
    engine = GraphMappingEngine(
        PROJECT_ROOT / "resources/graph_mappings",
        PROJECT_ROOT / "resources/ocsf/ocsf-1.7.0.compiled.json",
    )
    db = SQLiteDatabase(settings.sqlite_database)
    tid = UUID(baseline["target_id"])
    runtime = RuntimeSyncService(
        db,
        driver,
        "neo4j",
        baseline["database_id"],
        engine,
        replay_plan=scope,
        replay_dataset=args.replay_dataset,
    )
    state = INT09C["state"]
    before, audit = state(db), runtime.verify_target(tid)
    if (
        runtime.artifacts.reference.sha256 != INT09C["POLICY_SHA256"]
        or audit.present != len(baseline["record_ids"])
        or audit.confirmed != audit.present
        or audit.pending
        or audit.findings
    ):
        raise RuntimeError("TARGET_DRIFT")
    service = EvidenceRetrievalService(
        GraphQueryService(runtime, tid, scope.environment_id)
    )
    prefix = f"ds02:{scope.environment_id}:{scope.provenance_sha256}"
    ip = LiteralSubject(kind="LITERAL", value_type="IP", value="172.19.131.174")
    account = LiteralSubject(kind="LITERAL", value_type="USERNAME", value="jhall")
    # Separate explicit authorizations prevent cross-scope entity union.
    rows = {
        "UC.01_network": case(
            service,
            f"{prefix}:sensor:intranet_server",
            ip,
            f"Investigate scanning evidence for {ip.value}",
            "alert",
        ),
        "UC.01_web": case(
            service,
            f"{prefix}:host:intranet_server",
            ip,
            f"Investigate web probing evidence for {ip.value}",
            "http_request",
        ),
        "UC.02": case(
            service,
            f"{prefix}:host:intranet_server",
            account,
            f"Investigate account activity for {account.value}",
            "ssh_login_accepted",
        ),
    }
    preserved = before == state(db) and runtime.verify_target(tid) == audit
    coverage = all(
        row["status"] in ("COMPLETE", "PARTIAL")
        and row["stages"]
        and row["stages"][0]["events"] > 0
        for row in rows.values()
    )
    return {
        "outcome": "PASS" if preserved and coverage else "FAIL",
        "state_preserved": preserved,
        "session_snapshot": False,
        "cases": rows,
        "interpretation": "Offline fixture through INT.10A; SQLite and Neo4j readers are live",
    }


def live(args):
    settings = Settings()
    if (
        settings.sqlite_database != args.expect_database.resolve()
        or not settings.sqlite_database.is_file()
    ):
        return {"outcome": "BLOCKED", "reason": "SQLITE_PATH_MISMATCH_OR_UNAVAILABLE"}
    try:
        with open_driver(settings) as driver:
            try:
                driver.verify_connectivity()
            except (DriverError, Neo4jError, OSError) as exc:
                return {
                    "outcome": "BLOCKED",
                    "reason": "NEO4J_CONNECTION_UNAVAILABLE",
                    "exception": type(exc).__name__,
                }
            return against_target(args, settings, driver)
    except (DriverError, Neo4jError, OSError, RuntimeError, ValueError) as exc:
        return {
            "outcome": "BLOCKED",
            "reason": "RUNTIME_PREFLIGHT_OR_READBACK_FAILED",
            "exception": type(exc).__name__,
        }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runtime", action="store_true")
    parser.add_argument("--json", type=Path)
    for option in ("expect-database", "baseline", "replay-plan", "replay-dataset"):
        parser.add_argument(f"--{option}", type=Path)
    args = parser.parse_args()
    if args.runtime and not all(
        (args.expect_database, args.baseline, args.replay_plan, args.replay_dataset)
    ):
        parser.error(
            "--runtime requires explicit database, baseline, replay plan and dataset paths"
        )
    tests = subprocess.run(
        [
            sys.executable,
            "-B",
            "-m",
            "pytest",
            "backend/tests/test_int10d_evidence_reasoning.py",
            "-q",
            "--tb=short",
        ],
        cwd=PROJECT_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    passed = re.search(r"(\d+) passed", tests.stdout)
    offline = {
        "outcome": "PASS" if tests.returncode == 0 and passed else "FAIL",
        "passed": int(passed[1]) if passed else 0,
    }
    if offline["outcome"] == "FAIL":
        print(tests.stdout, file=sys.stderr)
    runtime = (
        live(args)
        if args.runtime and offline["outcome"] == "PASS"
        else {"outcome": "NOT_RUN"}
    )
    output = (
        json.dumps(
            {"offline": offline, "runtime": runtime, "live_llm_calls": 0}, indent=2
        )
        + "\n"
    )
    if args.json:
        args.json.write_text(output, encoding="utf-8", newline="\n")
    else:
        print(output, end="")
    return (
        0
        if offline["outcome"] == "PASS" and runtime["outcome"] in ("PASS", "NOT_RUN")
        else 2
    )


if __name__ == "__main__":
    raise SystemExit(main())
