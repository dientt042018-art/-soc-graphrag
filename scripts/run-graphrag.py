"""List verified contexts or run a Vietnamese question on the existing GraphRAG target."""

import argparse
import json
from dataclasses import asdict
from pathlib import Path

from pydantic import ValidationError
from soc_graphrag.modules.graphrag.context import ContextError
from soc_graphrag.modules.graphrag.models import GraphRAGRequest
from soc_graphrag.modules.graphrag.models import Capability, Mode, TimeWindow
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
            )
            try:
                runtime.catalog.resolve(request)
            except ContextError as exc:
                print(
                    f"CLARIFICATION [{exc}]. Dùng --list-context để xem các lựa chọn."
                )
                return 2
            result = runtime.live_service(cloud_approved=args.allow_cloud_data)(request)
            print(result["status"])
            response = result["response"]
            print(response["answer"])
            for citation in response["citations"]:
                ref = citation["reference"]
                print(f"[{citation['code']}] stage {ref['stage']} {ref['kind']}")
            if result["diagnostics"]:
                print(" ".join(result["diagnostics"]))
            if args.json:
                doc = {key: result[key] for key in ("status", "response", "diagnostics", "metrics", "stages")}
                args.json.write_text(
                    json.dumps(doc, default=str, ensure_ascii=False, indent=2) + "\n",
                    encoding="utf-8",
                )
            return 0 if result["status"] in ("COMPLETE", "PARTIAL") else 2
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
