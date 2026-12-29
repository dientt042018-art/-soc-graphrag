import json
from hashlib import sha256
from types import SimpleNamespace
from uuid import NAMESPACE_URL, uuid4, uuid5

import pytest
from auth_test_support import prepare, with_session
from fastapi.testclient import TestClient
from neo4j.exceptions import ServiceUnavailable

from soc_graphrag.api import dashboard
from soc_graphrag.api.dashboard import _mapping_registry
from soc_graphrag.core.config import Settings
from soc_graphrag.infrastructure.migrations import apply_migrations
from soc_graphrag.infrastructure.sqlite import SQLiteDatabase
from soc_graphrag.main import create_app
from soc_graphrag.modules.source_registry.models import SourceMetadata
from soc_graphrag.modules.source_registry.repository import SourceRepository

ENDPOINT = "/api/v1/dashboard/summary"


@pytest.fixture
def archive(tmp_path):
    database = SQLiteDatabase(tmp_path / "dashboard.sqlite3")
    mapping = {ref.mapping_id: ref for ref in _mapping_registry().references}
    with database.connect(immediate=True) as db:
        apply_migrations(db)
        registry = SourceRepository(db)
        env = registry.create_environment(name="Primary").environment_id
        other = registry.create_environment(name="Separate").environment_id
        disabled = registry.create_environment(name="Disabled").environment_id
        registry.disable_environment(disabled)
        sources = [
            registry.create_source(
                environment_id=e, metadata=SourceMetadata(name="Same display name")
            )
            for e in (env, env, other)
        ]
        # Reproduce an archived unknown-time row retained by migration 0010.
        db.execute("DROP TRIGGER normalized_events_require_time_on_insert")
        for index, (source, time, mapping_id) in enumerate(
            [
                (sources[0], 0, "suricata.alert"),
                (sources[0], 60_000, "suricata.alert"),
                (sources[1], 60_000, "suricata.flow"),
                (sources[1], None, "linux_auth.ssh_login_accepted"),
                (sources[1], 60_000 * 90, "suricata.flow"),
                (sources[2], 0, "suricata.alert"),
            ]
        ):
            ref = mapping[mapping_id]
            payload = {} if time is None else {"time": time}
            ref_json = ref.model_dump_json()
            if index == 4:
                ref_json = ref.model_copy(
                    update={"config_sha256": "0" * 64}
                ).model_dump_json()
            db.execute(
                """INSERT INTO normalized_events (
                event_id,processing_run_id,processing_unit_id,environment_id,source_id,class_uid,event_time,
                payload_json,payload_sha256,mapping_ref_json,schema_version,schema_compile_version,schema_sha256,
                transform_revisions_json,validation_report,validation_report_sha256,validation_correlation_id,
                validation_status,toolkit_version,evidence_quality_status,evidence_policy_id,evidence_policy_version,
                decision_policy_version,graph_eligible,stored_at)
                VALUES (?,'run',?,?,?,?,?,?,?,?,'1.7.0',1,?,'[]',X'7B7D',?,'correlation',?,'toolkit',
                'NOT_ASSESSED','technical-integrity','1.0.0','2.0.0',1,'2026-01-01T00:00:00Z')""",
                (
                    str(uuid5(NAMESPACE_URL, str(index))),
                    str(index),
                    str(source.environment_id),
                    str(source.source_id),
                    ref.class_uid,
                    time,
                    json.dumps(payload),
                    "0" * 64,
                    ref_json,
                    "0" * 64,
                    "0" * 64,
                    "INVALID" if time is None else "VALID",
                ),
            )
    settings = Settings(neo4j_password="")
    app = create_app(settings)
    app.state.infrastructure = SimpleNamespace(sqlite=database)
    app.state.dashboard_settings = settings
    app.state.auth_service = prepare(SQLiteDatabase(tmp_path / 'auth.db'))
    return app, database, env, other, disabled


def test_aggregates_historical_unknown_time_and_partial_graph(archive):
    app, database, env, other, _ = archive
    before = sha256(database.path.read_bytes()).digest()
    client = with_session(TestClient(app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 12345)),
                          app.state.auth_service)
    response = client.get(ENDPOINT, params={"environment_id": env})
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    body = response.json()
    assert body["summary"] == {
        "normalized_events": 5,
        "security_alerts": 2,
        "graph_events": None,
        "data_sources": 2,
    }
    assert body["time_range"]["missing_event_time"] == 1
    assert body["graph_overview"] is None
    assert body["diagnostics"] == [
        "UNVERIFIED_MAPPING_REFERENCE",
        "GRAPH_TARGET_UNCONFIGURED",
    ]
    assert len(body["event_timeline"]) <= 60
    assert sum(bucket["total_events"] for bucket in body["event_timeline"]) == 4
    assert sum(bucket["security_alerts"] for bucket in body["event_timeline"]) == 2
    assert {"event_type": "Unknown", "count": 1} in body["event_types"]
    assert len(body["recent_alerts"]) == 2
    assert body["recent_alerts"][0]["event_time"] == 60_000
    for field in ("signature", "severity", "source_ip", "destination_ip"):
        assert body["recent_alerts"][0][field] is None
    assert (
        client.get(ENDPOINT, params={"environment_id": other}).json()["summary"][
            "normalized_events"
        ]
        == 1
    )
    assert sha256(database.path.read_bytes()).digest() == before


def test_inclusive_filters_and_empty_scope(archive):
    app, _, env, _, _ = archive
    client = with_session(TestClient(app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 12345)),
                          app.state.auth_service)
    query = {"environment_id": env, "start_ms": 60_000, "end_ms": 60_000}
    body = client.get(ENDPOINT, params=query).json()
    assert body["summary"] == {
        "normalized_events": 2,
        "security_alerts": 1,
        "graph_events": None,
        "data_sources": 2,
    }
    assert body["event_timeline"] == [
        {
            "bucket_start_ms": 60_000,
            "bucket_end_ms": 60_001,
            "total_events": 2,
            "security_alerts": 1,
        },
    ]
    assert client.get(ENDPOINT, params={**query, "start_ms": 60_001}).status_code == 422
    empty = client.get(
        ENDPOINT, params={**query, "start_ms": 61_000, "end_ms": 62_000}
    ).json()
    assert empty["summary"]["normalized_events"] == 0
    assert empty["recent_alerts"] == empty["event_types"] == []


def test_scope_rejects_nonlocal_cross_site_disabled_and_unknown(archive):
    app, _, env, _, disabled = archive
    client = with_session(TestClient(app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 12345)),
                          app.state.auth_service)
    assert client.get(ENDPOINT, params={"environment_id": disabled}).status_code == 403
    assert client.get(ENDPOINT, params={"environment_id": uuid4()}).status_code == 404
    assert (
        client.get(
            ENDPOINT,
            params={"environment_id": env},
            headers={"Sec-Fetch-Site": "cross-site"},
        ).status_code
        == 403
    )
    remote = TestClient(app, client=("192.0.2.20", 12345))
    assert remote.get(ENDPOINT, params={"environment_id": env}).status_code == 403


def test_neo4j_unavailable_preserves_sqlite_results(archive, monkeypatch):
    app, _, env, _, _ = archive

    def unavailable(*args):
        raise ServiceUnavailable("private connection details")

    monkeypatch.setattr(dashboard, "_graph", unavailable)
    client = with_session(TestClient(app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 12345)),
                          app.state.auth_service)
    response = client.get(ENDPOINT, params={"environment_id": env})
    assert response.status_code == 200
    body = response.json()
    assert body["summary"]["normalized_events"] == 5
    assert body["summary"]["graph_events"] is None
    assert body["graph_overview"] is None
    assert "GRAPH_UNAVAILABLE" in body["diagnostics"]
    assert "private connection details" not in response.text
