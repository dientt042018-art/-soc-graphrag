"""Inspect local GraphRAG imports and compare regression failure IDs."""

import ast
import graphlib
import importlib.util
import json
import re
from pathlib import Path


def main():
    root = Path("backend/src/soc_graphrag/modules/graphrag")
    prefix = "soc_graphrag.modules.graphrag"
    modules = {}
    for path in sorted(root.rglob("*.py")):
        parts = list(path.relative_to(root).with_suffix("").parts)
        if parts and parts[-1] == "__init__":
            parts.pop()
        name = ".".join([prefix, *parts])
        modules[name] = path
    dependencies = {name: set() for name in modules}
    for name, path in modules.items():
        package = name if path.name == "__init__.py" else name.rpartition(".")[0]
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8-sig"))):
            targets = []
            if isinstance(node, ast.Import):
                targets = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                base = "." * node.level + (node.module or "")
                base = importlib.util.resolve_name(base, package) if node.level else base
                targets = [base, *(base + "." + alias.name for alias in node.names)]
            dependencies[name].update(t for t in targets if t in modules and t != name)
    try:
        order = list(graphlib.TopologicalSorter(dependencies).static_order())
        cycle = None
    except graphlib.CycleError as exc:
        order, cycle = [], str(exc)

    def failures(path):
        lines = Path(path).read_text(encoding="utf-8-sig", errors="replace").splitlines()
        return {re.split(r" - ", line, maxsplit=1)[0].replace("\\", "/")
                for line in lines if re.match(r"^(FAILED|ERROR) backend[\\/]tests", line)}

    current = failures("data/redesign06b-regression-final.txt")
    baseline = failures("data/redesign07-baseline-attribution.txt")
    trace = Path("data/redesign07-baseline-attribution.txt").read_text(
        encoding="utf-8-sig", errors="replace")
    sections = re.split(r"^_{5,} (.*?) _{5,}\s*$", trace, flags=re.MULTILINE)
    details = []
    for node in sorted(current | baseline):
        case = node.rsplit("::", 1)[-1]
        message = next((sections[i + 1] for i in range(1, len(sections) - 1, 2)
                        if sections[i] == case or sections[i].endswith("." + case)
                        or sections[i] == "ERROR at setup of " + case), "")
        errors = [line[4:] for line in message.splitlines() if line.startswith("E   ")]
        fixture = any("ValidationError" in line and
                      ("ProducerAttestation" in line or "ApprovedSourceConfiguration" in line)
                      for line in errors)
        details.append({"node": node, "attribution": "PRE_EXISTING" if node in current & baseline
                        else "UNRESOLVED", "fixture_validation_mismatch": fixture,
                        "baseline_errors": errors[:4]})
    Path("data/redesign07-regression-attribution.json").write_text(
        json.dumps(details, indent=2), encoding="utf-8")
    report = {
        "modules": [str(p).replace("\\", "/") for p in modules.values()],
        "dependencies": {k: sorted(v) for k, v in dependencies.items()},
        "topological_order": order, "cycle": cycle,
        "same_failure_ids": sorted(current & baseline),
        "current_only": sorted(current - baseline), "baseline_only": sorted(baseline - current),
    }
    Path("data/redesign07-preflight.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"{len(modules)} modules; cycle={cycle}; matching failures={len(current & baseline)}; "
          f"current only={len(current - baseline)}; baseline only={len(baseline - current)}")


if __name__ == "__main__":
    main()
