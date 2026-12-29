import sqlite3
from hashlib import sha256
from types import SimpleNamespace
from uuid import uuid4

import pytest
import test_dashboard
from auth_test_support import with_session
from fastapi.testclient import TestClient
from test_raw_persistence import STREAM, TOPIC, persist, provision

from soc_graphrag.api import pipeline
from soc_graphrag.infrastructure.kafka.consumer import KafkaRecord
from soc_graphrag.modules.raw_ingestion.models import QuarantineReason
from soc_graphrag.modules.raw_ingestion.repository import RawRepository
from soc_graphrag.modules.source_registry.repository import SourceRepository

ENDPOINT = "/api/v1/pipeline/summary"
dashboard_archive = test_dashboard.archive


@pytest.fixture
def monitoring(dashboard_archive):
    app, database, env, other, disabled = dashboard_archive
    _, _, raw_context = provision(database)
    app.state.infrastructure.neo4j = SimpleNamespace(is_available=lambda: False)

    async def unavailable():
        return False

    app.state.acquisition = SimpleNamespace(
        is_topic_available=unavailable,
        is_accepting=lambda: True,
    )
    raw = RawRepository(database)
    first = persist(raw, raw_context, raw=b"opaque archive data")
    for index in range(1, 22):
        persist(raw, raw_context, offset=index, raw=b"opaque conflicting data")
    raw.persist_quarantine(
        STREAM,
        KafkaRecord(TOPIC, 1, 25, None, b"unscoped private data", None),
        QuarantineReason.MALFORMED_ENVELOPE,
    )
    client = with_session(TestClient(app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 12345)),
                          app.state.auth_service)
    return client, database, env, other, disabled, raw_context, first


def test_scoped_counts_error_limit_redaction_and_no_writes(monitoring):
    client, database, env, _, _, context, _ = monitoring
    before = sha256(database.path.read_bytes()).digest()
    selected = client.get(ENDPOINT, params={"environment_id": context.environment_id})
    other = client.get(ENDPOINT, params={"environment_id": env})
    assert selected.status_code == other.status_code == 200
    assert selected.headers["cache-control"] == "no-store"
    assert selected.json()["generated_at"].endswith("Z")
    with database.read_only() as db:
        raw, scoped_quarantine = (
            db.execute(query, (str(context.environment_id),)).fetchone()[0]
            for query in (
                "SELECT count(*) FROM raw_records WHERE environment_id = ?",
                "SELECT count(*) FROM raw_quarantine WHERE existing_raw_record_id IN "
                "(SELECT raw_record_id FROM raw_records WHERE environment_id = ?)",
            )
        )
    body = selected.json()
    assert body["summary"] == {
        "raw_records": raw,
        "normalized_events": 0,
        "graph_events": None,
        "quarantined_records": scoped_quarantine,
    }
    assert (raw, scoped_quarantine) == (1, 21)
    assert body["source_statistics"] == [
        {
            "source_id": str(context.source_id),
            "name": "Fixture source",
            "counts": body["summary"],
        }
    ]
    errors = body["recent_errors"]
    assert len(errors) == 20
    assert {row["code"] for row in errors} == {"MESSAGE_ID_CONFLICT"}
    assert all(row["source_id"] == str(context.source_id) for row in errors)
    assert [row["recorded_at"] for row in errors] == sorted(
        (row["recorded_at"] for row in errors),
        reverse=True,
    )
    assert "private data" not in selected.text and "opaque" not in selected.text
    assert other.json()["summary"] == {
        "raw_records": 0,
        "normalized_events": 5,
        "graph_events": None,
        "quarantined_records": 0,
    }
    assert sorted(
        row["counts"]["normalized_events"] for row in other.json()["source_statistics"]
    ) == [2, 3]
    assert other.json()["recent_errors"] == []
    assert {status["id"]: status["status"] for status in body["services"]} == {
        "gateway": "DEGRADED",
        "kafka": "UNAVAILABLE",
        "worker": "UNKNOWN",
        "sqlite": "HEALTHY",
        "neo4j": "UNAVAILABLE",
    }
    assert sha256(database.path.read_bytes()).digest() == before


def test_empty_environment_and_access_boundary(monitoring):
    client, database, _, _, disabled, *_ = monitoring
    with SourceRepository.transaction(database, write=True) as registry:
        empty = registry.create_environment(name="Empty").environment_id
    response = client.get(ENDPOINT, params={"environment_id": empty})
    assert response.status_code == 200
    body = response.json()
    assert body["source_statistics"] == body["recent_errors"] == []
    assert body["summary"] == {
        "raw_records": 0,
        "normalized_events": 0,
        "graph_events": None,
        "quarantined_records": 0,
    }
    assert client.get(ENDPOINT, params={"environment_id": disabled}).status_code == 403
    assert client.get(ENDPOINT, params={"environment_id": uuid4()}).status_code == 404
    assert client.get(ENDPOINT).status_code == 422
    assert (
        client.get(
            ENDPOINT,
            params={"environment_id": empty},
            headers={"sec-fetch-site": "cross-site"},
        ).status_code
        == 403
    )
    remote = TestClient(client.app, client=("192.0.2.80", 9999))
    assert remote.get(ENDPOINT, params={"environment_id": empty}).status_code == 403


def test_partial_sqlite_count_keeps_other_metrics(monitoring, monkeypatch):
    client, _, env, *_ = monitoring
    monkeypatch.setitem(
        pipeline._COUNTS,
        "quarantined_records",
        "SELECT * FROM missing_table WHERE id = ?",
    )
    body = client.get(ENDPOINT, params={"environment_id": env}).json()
    assert body["summary"]["quarantined_records"] is None
    assert body["summary"]["normalized_events"] == 5
    assert all(
        row["counts"]["quarantined_records"] is None
        for row in body["source_statistics"]
    )
    assert "QUARANTINED_RECORDS_UNAVAILABLE" in body["diagnostics"]
    assert (
        next(s for s in body["services"] if s["id"] == "sqlite")["status"] == "DEGRADED"
    )


def test_graph_counts_and_unknown_target_are_independent_of_sqlite(
    monitoring, monkeypatch
):
    client, _, _, _, _, context, _ = monitoring
    client.app.state.infrastructure.neo4j.is_available = lambda: True
    params = {"environment_id": context.environment_id}
    assert (
        "GRAPH_TARGET_UNCONFIGURED"
        in client.get(ENDPOINT, params=params).json()["diagnostics"]
    )
    monkeypatch.setattr(
        pipeline, "_graph_counts", lambda *args: ({str(context.source_id): 3}, None)
    )
    assert client.get(ENDPOINT, params=params).json()["summary"]["graph_events"] == 3
    monkeypatch.setattr(
        pipeline, "_graph_counts", lambda *args: ({str(uuid4()): 1}, None)
    )
    body = client.get(ENDPOINT, params=params).json()
    assert body["summary"]["graph_events"] is None
    assert "GRAPH_SOURCE_MISMATCH" in body["diagnostics"]


def test_raw_totals_use_scoped_index_and_unavailable_storage_is_not_zero(monitoring):
    client, database, _, _, _, context, _ = monitoring
    with database.read_only() as db:
        plan = db.execute(
            "EXPLAIN QUERY PLAN " + pipeline._COUNTS["raw_records"],
            (str(context.environment_id),),
        ).fetchall()
    assert any(
        "SEARCH r USING INDEX" in row[-1] and "client_id=?" in row[-1] for row in plan
    )
    client.app.state.infrastructure.sqlite = SimpleNamespace(
        read_only=lambda: (_ for _ in ()).throw(
            sqlite3.OperationalError("internal private message")
        ),
    )
    response = client.get(ENDPOINT, params={"environment_id": context.environment_id})
    assert response.status_code == 503
    assert "private message" not in response.text


def test_normalization_stage_counts_completed_records_from_state(monitoring):
    client, database, _, _, _, context, saved = monitoring
    with database.connect(immediate=True) as db:
        db.execute(
            "UPDATE raw_processing_state SET status='COMPLETED', quality_decision='HOLD', "
            "attempt_count=1, processing_run_id='fixture-run', processing_unit_id='fixture-unit', "
            "snapshot_sha256=? WHERE raw_record_id=?",
            ("0" * 64, str(saved.receipt.raw_record_id)),
        )
    body = client.get(
        ENDPOINT, params={"environment_id": context.environment_id}
    ).json()
    stage = next(s for s in body["stages"] if s["id"] == "normalization")
    assert (stage["count"], stage["status"]) == (1, "UNKNOWN")
    assert body["summary"]["normalized_events"] == 0
