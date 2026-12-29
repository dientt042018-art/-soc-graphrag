"""Record observed local Python dependencies during the live benchmark."""
import ast
import json
import runpy
import sys
from collections import defaultdict
from pathlib import Path

root = Path.cwd()
calls = defaultdict(set)


def trace(frame, event, _argument):
    if event != "call":
        return
    path = frame.f_code.co_filename.replace("\\", "/")
    prefix = root.as_posix() + "/"
    if not path.lower().startswith(prefix.lower()):
        return
    path = path[len(prefix):]
    if not path.startswith(("backend/src/", "scripts/redesign02b")):
        return
    caller = frame.f_back
    calls[(path, frame.f_code.co_qualname, frame.f_code.co_firstlineno)].add(
        f"{Path(caller.f_code.co_filename).name}:{caller.f_code.co_qualname}" if caller else ""
    )


sys.setprofile(trace)
try:
    runpy.run_path("scripts/redesign02b_benchmark.py", run_name="__main__")
finally:
    sys.setprofile(None)

files = {}
for (name, function, line), callers in sorted(calls.items()):
    if name not in files:
        source = (root / name).read_text(encoding="utf-8-sig")
        functions = {
            min([node.lineno, *(decorator.lineno for decorator in node.decorator_list)]):
            node.end_lineno - node.lineno + 1
            for node in ast.walk(ast.parse(source)) if isinstance(node, ast.FunctionDef)
        }
        files[name] = {"file_loc": len(source.splitlines()), "functions": [], "_loc": functions}
    files[name]["functions"].append({
        "function": function, "line": line, "function_loc": files[name]["_loc"].get(line),
        "callers": sorted(callers),
    })

def responsibility(path):
    name = Path(path).name
    if name in {"redesign02b_retrieval.py", "graph.py", "retrieval_v21.py",
                "runtime_retrieval_v21.py", "retrieval_rules_v21.py"}:
        return "A", "Typed operations, guarded queries or canonical rule evaluation", "KEEP"
    if "/knowledge_graph/" in path:
        return "B", "Projection verification, sync binding, policy or ACK state", "KEEP"
    if name in {"redesign02b_benchmark.py", "graphrag.py", "context.py", "runtime.py"}:
        return "E", "Replay and Workspace fixture wiring", "KEEP"
    return "C", "Shared runtime, configuration or storage", "KEEP"


for path, entry in files.items():
    del entry["_loc"]
    entry["category"], entry["responsibility"], entry["migration"] = responsibility(path)

Path("data/redesign02d-observed-dependencies.json").write_text(
    json.dumps(files, ensure_ascii=False, indent=2), encoding="utf-8"
)
