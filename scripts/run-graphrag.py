"""List verified contexts or run a Vietnamese question on the existing GraphRAG target."""

import argparse
import json
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from pathlib import Path

from pydantic import ValidationError
from soc_graphrag.modules.graph_retrieval import RetrievalBudget
from soc_graphrag.modules.graphrag.context import ContextError
from soc_graphrag.modules.graphrag.models import GraphRAGRequest
from soc_graphrag.modules.graphrag.query_models import Capability, Mode, TimeWindow
from soc_graphrag.modules.graphrag.runtime import open_runtime


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--list-context", action="store_true")
    parser.add_argument("--question")
    parser.add_argument("--mode", choices=tuple(Mode), default=Mode.QUERY)
    parser.add_argument("--environment")
    parser.add_argument("--target")
    parser.add_argument("--allow-source", action="append", default=[])
    parser.add_argument("--all-sources", action="store_true")
    parser.add_argument("--source")
    parser.add_argument("--allow-scope", action="append", default=[])
    parser.add_argument("--scope")
    parser.add_argument("--start-ms", type=int)
    parser.add_argument("--end-ms", type=int)
    parser.add_argument("--capability", choices=tuple(Capability), action="append")
    parser.add_argument("--max-tool-calls", type=int, default=100)
    parser.add_argument("--replay-plan", type=Path)
    parser.add_argument("--replay-dataset", type=Path)
    parser.add_argument("--live", action="store_true")
    parser.add_argument(
        "--allow-cloud-data",
        action="store_true",
        help="Approve the question and minimized evidence for Gemini",
    )
    parser.add_argument(
        "--json",
        type=Path,
        help="Write result metadata, answer and citation pointers without evidence blobs",
    )
    args = parser.parse_args()
    if not args.list_context and not (args.live and args.allow_cloud_data):
        parser.error("A question requires explicit --live and --allow-cloud-data")
    try:
        with open_runtime(
            replay_plan=args.replay_plan, replay_dataset=args.replay_dataset
        ) as runtime:
            if args.list_context:
                catalog = asdict(runtime.catalog)
                print(json.dumps(catalog, default=str, ensure_ascii=False, indent=2))
                return 0
            request = GraphRAGRequest(
                question=args.question
                if args.question is not None
                else input("Câu hỏi: "),
                mode=args.mode,
                environment=args.environment,
                target=args.target,
                allow_all_sources=args.all_sources,
                allowed_sources=tuple(args.allow_source),
                source=args.source,
                allowed_scopes=tuple(args.allow_scope),
                scope=args.scope,
                time=TimeWindow(start_ms=args.start_ms, end_ms=args.end_ms)
                if args.start_ms is not None or args.end_ms is not None
                else None,
                capabilities=frozenset(Capability(c) for c in args.capability)
                if args.capability
                else frozenset(Capability),
                budget=RetrievalBudget(max_tool_calls=args.max_tool_calls),
            )
            try:
                runtime.catalog.resolve(request)
            except ContextError as exc:
                print(
                    f"CLARIFICATION [{exc}]. Dùng --list-context để xem các lựa chọn."
                )
                return 2
            result = runtime.live_service(cloud_approved=args.allow_cloud_data).run(
                request
            )
            print(result.status)
            if result.response:
                print(result.response.answer)
                if activities := result.response.http_activities:
                    print(
                        f"Hoạt động HTTP đã xác minh ({len(activities.rows)}/{activities.observed_events})"
                    )
                    for row in activities.rows:
                        when = "—"
                        if row.time_ms is not None:
                            try:
                                when = (
                                    datetime(1970, 1, 1, tzinfo=UTC)
                                    + timedelta(milliseconds=row.time_ms)
                                ).isoformat()
                            except OverflowError:
                                when = "—"
                        print(
                            f"[{row.citation}] {when}  {row.method or '—'}  {row.path or '—'}  {row.status_code or '—'}"
                        )
                if detail := result.response.generation.validation:
                    print(
                        f"INT.10E {detail.stage}/{detail.issue} {detail.field or ''}".rstrip()
                    )
                for assessment in result.response.assessments:
                    print(f"{assessment.hypothesis_id} {assessment.status}")
                for citation in result.response.citations:
                    print(
                        f"[{citation.code}] stage {citation.reference.stage} {citation.reference.kind}"
                    )
            if result.diagnostics:
                print(" ".join(result.diagnostics))
            if args.json:
                doc = result.model_dump(mode="json", exclude={"reasoning", "request"})
                if result.reasoning:
                    query = result.reasoning.query
                    doc["query_status"] = query.status
                    doc["query_provider_error"] = query.provider_error
                    doc["stages"] = [
                        {
                            "number": stage.number,
                            "status": stage.execution.status
                            if stage.execution
                            else None,
                        }
                        for stage in result.reasoning.stages
                    ]
                args.json.write_text(
                    json.dumps(doc, ensure_ascii=False, indent=2) + "\n",
                    encoding="utf-8",
                )
            return 0 if result.status in ("COMPLETE", "PARTIAL") else 2
    except (ContextError, ValidationError, OSError, EOFError) as exc:
        reason = (
            str(exc)
            if isinstance(exc, ContextError)
            else "INVALID_INPUT_OR_OUTPUT_PATH"
        )
        print(f"BLOCKED [{reason}]")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
