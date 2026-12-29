"""Check natural and selected queries through the actual Workspace API with scripted QU."""
import json
from contextlib import nullcontext
from functools import partial
from types import SimpleNamespace

import deepseek_quality01b as base
from quality02a_expressiveness import authority_for
from quality03b_frozen_responses import load_fixtures, traces
from soc_graphrag.infrastructure.llm import StructuredResponse


def main():
    data = base.DATA
    settings = base.Settings(graphrag_allow_cloud=True)
    registered = json.loads((data / "quality02d-preregistered.json").read_text(encoding="utf-8"))
    fixtures = registered["panel"]
    frozen = load_fixtures()
    ssh_case = next(r["result"] for r in traces("quality02d-targeted-attempts.jsonl")
                    if r.get("case_id") == "U26")
    lab = json.loads((data / "quality02b-expressiveness.json").read_text(encoding="utf-8"))
    alerts = lab["scripted"]["canonical"]["result"]
    corpus = json.loads((data / "simp01b/adjudication.json").read_text(encoding="utf-8-sig"))
    plan = base.PROJECT_ROOT / settings.graphrag_replay_plan if settings.graphrag_replay_plan else None
    dataset = base.PROJECT_ROOT / settings.graphrag_replay_dataset if settings.graphrag_replay_dataset else None

    def first_event(doc, subtype):
        return next(row["props"] for row in doc["graph"]["events"] if row["props"]["source_event_type"] == subtype)

    def event_ref(event):
        return {"kind": "event", "id": event["record_id"], "projection_fingerprint": event["projection_fingerprint"]}

    account = ssh_case["experiment"]["operations"][0]["account"]
    ssh_event = first_event(ssh_case, "ssh_login_accepted")
    audit_event = next(row["props"] for row in ssh_case["graph"]["events"]
                       if row["props"]["source_event_type"] in ("user_auth", "user_acct", "user_start"))
    alert_event = first_event(alerts, "alert")
    ip_entity = next(r["props"] for r in frozen["H02"]["graph"]["entities"] if r["props"]["entity_type"] == "IPAddress")
    body = {**fixtures["U26"], "source_ids": [], "scope": None, "time": None, "cloud_approved": True}
    with base.open_runtime(settings=settings, replay_plan=plan, replay_dataset=dataset) as runtime:
        contexts = [runtime.catalog.resolve(base.build_request(base.WorkspaceQuery.model_validate(r["workspace_request"]),
                                                              runtime.catalog))
                    for r in sorted(corpus, key=lambda r: r["case_id"])]
        assert base.fingerprint(runtime, contexts) == registered["snapshot"]
        authority = authority_for(runtime, base.build_request(base.WorkspaceQuery.model_validate(body), runtime.catalog))
        host = authority.scopes.index(fixtures["U26"]["scope"])
        mail_label = fixtures["U26"]["scope"].rsplit(":", 1)[-1]
        from datetime import UTC, datetime
        time_ms = ssh_event["record_time_ms"]
        absolute = datetime.fromtimestamp(time_ms / 1000, UTC).isoformat()
        search = {"operation": "search", "event": "ssh_login_accepted", "account": account,
                  "status": 1, "scope_ref": host}
        net = {**fixtures["H02"], "cloud_approved": True}
        case_map = {}

        def add(name, question, fixture, operations, status="COMPLETE", refs=()):
            case_map[name] = ({**fixture, "question": question, "selected_objects": list(refs)}, operations, status)

        add("natural_host", f"Tìm SSH thành công của {account} trên máy chủ {mail_label}.", body, [search])
        add("natural_time", f"SSH thành công của {account} trên {mail_label} tại {absolute}.", body, [
            {**search, "start_ms": time_ms, "end_ms": time_ms}])
        add("natural_audit_pairs", fixtures["U26"]["question"], body,
            [search, {"operation": "correlate", "seed": 0, "rule": "ssh_audit"}])
        alert = first_event(frozen["U15"], "alert")
        http = first_event(frozen["U15"], "http_request")
        add("natural_cross_source", fixtures["U15"]["question"], body, [
            {"operation": "search", "event": subtype, "ip": alert["src_ip"],
             "source_ref": authority.sources.index(event["source_id"])}
            for subtype, event in (("alert", alert), ("http_request", http))
        ], "PARTIAL")
        add("selected_alert", "Tìm Flow tương ứng với cảnh báo này.", net,
            [{"operation": "correlate", "selected_seed": 0, "rule": "alert_flow"}], refs=[event_ref(alert_event)])
        add("selected_ssh", "Tìm hoạt động Linux Audit liên quan đến sự kiện này.", fixtures["U26"],
            [{"operation": "correlate", "selected_seed": 0, "rule": "ssh_audit"}], refs=[event_ref(ssh_event)])
        add("selected_ip", "Tìm Flow ghi nhận thực thể IP này ở vai trò nguồn.", net,
            [{"operation": "traverse", "selected_seed": 0, "role": "source_ip", "event": "flow"}],
            refs=[{"kind": "entity", "id": ip_entity["entity_id"]}])
        scoped_account = next(r["props"] for r in frozen["U28"]["graph"]["entities"]
                              if r["props"]["entity_type"] == "Account")
        add("selected_account", "Tìm hoạt động đăng nhập SSH của thực thể tài khoản này.", body,
            [{"operation": "traverse", "selected_seed": 0, "role": "observed_account",
              "event": "ssh_login_accepted"}], refs=[{"kind": "entity", "id": scoped_account["entity_id"]}])
        add("multiple_selected", "Đối chiếu cảnh báo với các luồng liên quan và xem chi tiết sự kiện SSH.", body,
            [{"operation": "correlate", "selected_seed": 0, "rule": "alert_flow"},
             {"operation": "inspect", "selected_seed": 1}], refs=[event_ref(alert_event), event_ref(ssh_event)])
        add("selected_pair", "Đối chiếu hai sự kiện đã chọn theo quy tắc SSH–Audit.", fixtures["U26"],
            [{"operation": "correlate", "selected_seed": 0, "rule": "ssh_audit"},
             {"operation": "inspect", "selected_seed": 1}], refs=[event_ref(ssh_event), event_ref(audit_event)])
        add("selection_not_filter", "Xem cảnh báo này và liệt kê độc lập các lần đăng nhập SSH.", body,
            [{"operation": "inspect", "selected_seed": 0}, search], refs=[event_ref(alert_event)])
        for name, question in (
            ("no_selection", "Cảnh báo này có flow nào?"),
            ("unknown_source", "Tìm cảnh báo từ máy chủ không xác định."),
            ("ambiguous_time", "Tìm SSH trong ca trước."),
        ):
            add(name, question, body, [{"operation": "clarify", "reason": "Cần xác định đối tượng hoặc phạm vi."}],
                "CLARIFICATION")
        add("outside_scope", "Xem chi tiết cảnh báo này.", fixtures["U26"], [], "BLOCKED", [event_ref(alert_event)])
        add("stale_event", "Xem chi tiết sự kiện SSH này.", fixtures["U26"], [], "BLOCKED",
            [{**event_ref(ssh_event), "projection_fingerprint": "0" * 64}])
        add("invalid_source_ref", "Tìm cảnh báo ở nguồn ngoài phạm vi.", body,
            [{"operation": "search", "event": "alert", "source_ref": len(authority.sources)}], "BLOCKED")
        add("invalid_scope_ref", "Tìm cảnh báo trên máy ngoài phạm vi.", body,
            [{"operation": "search", "event": "alert", "scope_ref": len(authority.scopes)}], "BLOCKED")
        add("outside_time", "Tìm flow sau cửa sổ được cấp.", net,
            [{"operation": "search", "event": "flow", "start_ms": net["time"]["end_ms"] + 1}], "BLOCKED")
        by_question = {r[0]["question"]: key for key, r in case_map.items()}
        prompts = {}

        class Scripted:
            def generate(self, system, text, schema):
                payload = json.loads(text)
                name = by_question[payload["question"]]
                prompts[name] = payload
                assert schema == base.SPECIFIC and "Do not silently drop conditions" in system
                assert all(ref["id"] not in text for ref in case_map[name][0]["selected_objects"])
                return StructuredResponse(json.dumps({"requests": case_map[name][1]}))

        app = base.create_app(settings)
        app.state.infrastructure = SimpleNamespace(sqlite=None)
        app.dependency_overrides[base.runtime_factory] = lambda: lambda **_: nullcontext(runtime)
        app.dependency_overrides[base.service_factory] = lambda: lambda rt: partial(base.workspace, rt, client=Scripted())
        results = {}
        with base.TestClient(app, base_url="http://127.0.0.1:8094", client=("127.0.0.1", 31000)) as api:
            for name, (request, ops, status) in case_map.items():
                reply = api.post("/api/v1/graphrag/query", json={**request, "cloud_approved": True})
                reply.raise_for_status()
                result = reply.json()
                assert result["status"] == status, (name, result["status"], result["diagnostics"])
                assert result["experiment"]["operations"] == ops
                result["experiment"].pop("archive_grants", None)
                results[name] = result
        for name in ("outside_scope", "stale_event"):
            assert name not in prompts and results[name]["diagnostics"] == ["SELECTED_OBJECT_UNAVAILABLE"]
            assert not results[name]["evidence"]
        for name in ("invalid_source_ref", "invalid_scope_ref", "outside_time"):
            assert not results[name]["metrics"]["neo4j_reads"]
        def events(name):
            return [e["props"] for e in results[name]["graph"]["events"]]

        assert len(events("natural_host")) == 3
        assert [e["record_id"] for e in events("natural_time")] == [ssh_event["record_id"]]
        assert {e["source_id"] for e in events("natural_cross_source")} == {alert["source_id"], http["source_id"]}
        assert len(events("selected_ip")) == 5
        assert events("selected_account")
        assert all(scoped_account["identity_scope"] in (
            e.get("host_scope"), e.get("sensor_scope"), e.get("account_observation_scope")
        ) for e in events("selected_account"))
        for name, count in (("natural_audit_pairs", 3), ("selected_alert", 1), ("selected_ssh", 1)):
            assert sum(len(o.get("matches", [])) for s in results[name]["experiment"]["sections"]
                       for o in s["outputs"]) == count
        assert ssh_event["record_id"] in {e["record_id"] for e in events("multiple_selected")}
        assert {e["record_id"] for e in events("selected_pair")} == {ssh_event["record_id"], audit_event["record_id"]}
        assert {e["record_id"] for e in events("selection_not_filter")} == {
            alert_event["record_id"], *(e["record_id"] for e in events("natural_host"))
        }
        assert base.fingerprint(runtime, contexts) == registered["snapshot"]
        (data / "graphrag-context-acceptance.json").write_text(json.dumps({
            "snapshot": registered["snapshot"], "requests": {k: v[0] for k, v in case_map.items()},
            "prompts": prompts, "responses": results,
        }, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"{len(results)} Workspace API cases verified")


if __name__ == "__main__":
    main()
