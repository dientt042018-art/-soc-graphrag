"""Replay frozen verified projections through the current Workspace serializer."""
import json
import re
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from soc_graphrag.modules.graphrag.workspace import workspace


DATA = Path("data")
KINDS = {"events": "event", "entities": "entity", "correlations": "pair",
         "relationships": "physical_path", "aggregations": "aggregate"}


def traces(name):
    return [json.loads(line) for line in (DATA / name).read_text(encoding="utf-8").splitlines()]


def frozen_result(before):
    pointers = {}
    for citation in before["response"]["citations"]:
        ref = citation["reference"]
        kind = KINDS[ref["kind"]]
        pointer = {"kind": kind, "slot": [ref["stage"] - 1, 0]}
        if kind in ("event", "entity"):
            pointer["id"] = ref["key"]
        elif kind == "physical_path":
            pointer["edge_id"] = ref["key"]
        pointers[citation["code"]] = pointer
    experiment = before["experiment"]
    context = before["context"]
    scopes = [context["selected_scope"]] if context.get("selected_scope") else context.get("allowed_scopes", [])
    return {"context": context, "projection": {
        "authority": {"scopes": scopes}, "sections": experiment["sections"], "citations": pointers,
    }, "metrics": before["metrics"], **{
        name: experiment[name] for name in ("operations", "initial_operations", "follow_up_error")}}


def replay(before):
    frozen = frozen_result(before)
    with (patch("soc_graphrag.modules.graphrag.workspace.run", return_value=frozen),
          patch("soc_graphrag.modules.graphrag.workspace.grant", side_effect=lambda _, props: props["record_id"])):
        # Supply a dummy client so the Workspace serializer does not construct a provider.
        after = workspace(None, SimpleNamespace(mode=before["response"]["mode"]), client=object())
    for key in ("evidence", "graph", "stages", "status"):
        assert before[key] == after[key], key
    assert before["response"]["citations"] == after["response"]["citations"]
    assert set(after["experiment"]["archive_grants"]) == {
        row["props"]["record_id"] for row in before["graph"]["events"]
        if all(row["props"].get(field) for field in ("payload_sha256", "projection_fingerprint", "source_id"))
    }
    answer = after["response"]["answer"]
    assert set(re.findall(r"\[(E\d+)\]", answer)) <= set(frozen["projection"]["citations"])
    return after


def load_fixtures():
    fixtures = {}
    for row in traces("quality02d-panel-attempts.jsonl"):
        if row.get("arm") == "P1" and row["case_id"] in ("U02", "U28", "U15"):
            fixtures[row["case_id"]] = row["result"]
    for row in traces("quality02d-targeted-attempts.jsonl"):
        if row.get("case_id") in ("H01", "H02"):
            fixtures[row["case_id"]] = row["result"]
    for label, filename, group in (
        ("grouped", "quality02b-expressiveness.json", "graph_aggregation"),
        ("pagination", "quality02b-expressiveness.json", "pagination"),
        ("partial_count", "quality02c-grounding.json", "restricted_account_distinct"),
        ("unauthorized", "quality02b-expressiveness.json", "restricted_account_endpoint"),
        ("empty_identity", "quality02b-expressiveness.json", "scoped_identity_negative"),
        ("unsupported_grouped_exists", "quality02a-expressiveness.json", "grouped_exists"),
    ):
        fixtures[label] = json.loads((DATA / filename).read_text(encoding="utf-8"))["scripted"][group]["result"]
    return fixtures


def main():
    fixtures = load_fixtures()
    expected = {
        "U02": ("3 bản ghi alert",), "U28": ("3 danh tính theo phạm vi",),
        "U15": ("3 bản ghi alert", "41 bản ghi http_request"),
        "H01": ("chính xác 3 cặp tương quan", "chưa xác minh cùng phiên"),
        "H02": ("3 đường liên kết vật lý", "5 bản ghi flow", "chính xác 1 danh tính"),
        "grouped": ("chính xác 18", "alert 3", "dns 8", "flow 7"),
        "pagination": ("chính xác 72", "50 bản ghi", "trang đã truy xuất"),
        "partial_count": ("Đã quan sát 0 danh tính", "Chưa xác định tổng đầy đủ"),
        "unauthorized": ("ENDPOINT_SCOPE",), "empty_identity": ("Không có kết quả phù hợp",),
        "unsupported_grouped_exists": ("GROUPED_EXISTS",),
    }
    records = {}
    for label, before in fixtures.items():
        after = replay(before)
        answer = after["response"]["answer"]
        assert all(text in answer for text in expected[label]), (label, answer)
        assert after["response"]["generation"]["llm_status"] == "NOT_RUN"
        if label in ("unauthorized", "partial_count", "unsupported_grouped_exists"):
            assert "Không có kết quả phù hợp" not in answer
        records[label] = {
            "before": before["response"]["answer"], "after": answer,
            "coverage": after["response"]["coverage"], "citations": after["response"]["citations"],
            "status": after["status"],
        }
    assert records["pagination"]["coverage"][0]["next_offset"] == 50
    assert records["pagination"]["coverage"][1]["exact_count"] == 72
    assert records["partial_count"]["coverage"][-1]["exact_count"] is None
    (DATA / "quality03b-frozen-responses.json").write_text(
        json.dumps(records, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"{len(records)} frozen responses verified")


if __name__ == "__main__":
    main()
