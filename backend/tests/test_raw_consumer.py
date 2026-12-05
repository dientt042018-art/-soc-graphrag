# ruff: noqa: F811
# Imported pytest fixtures are injected by name into the tests below.
from collections import deque
from dataclasses import replace
from threading import Event
from unittest.mock import Mock

import pytest
from test_raw_persistence import (  # noqa: F401
    RAW,
    STREAM,
    TOPIC,
    counts,
    database,
    delivery,
    provisioned,
    repo,
)

from soc_graphrag.core.config import Settings
from soc_graphrag.infrastructure.kafka.admin import TopicIdentity
from soc_graphrag.infrastructure.kafka.consumer import KafkaRecord
from soc_graphrag.infrastructure.kafka.errors import (
    KafkaAdapterError,
    KafkaOffsetUnavailable,
)
from soc_graphrag.modules.raw_ingestion.errors import (
    RawIntegrityError,
    TransportIntegrityError,
)
from soc_graphrag.modules.raw_ingestion.models import KafkaCoordinates, QuarantineReason
from soc_graphrag.worker.raw_consumer import RawConsumerWorker, WorkerStopped

IDENTITY = TopicIdentity(STREAM.cluster_id, STREAM.topic_incarnation, frozenset({0, 1, 2}))


class FakeConsumer:
    def __init__(self, stop, records, committed=None):
        self.stop = stop
        self.records = deque(records)
        self.committed = {1: None} if committed is None else committed
        self.low = 0
        self.high = 100
        self.starts = {}
        self.commits = []
        self.closed = False
        self.polls = []
        self.before_commit = lambda: None
        self.lose = False

    def subscribe_managed(self, topic, resolve, revoke):
        assert topic == TOPIC
        self.resolve = resolve
        self.revoke = revoke
        self.starts = resolve(frozenset(self.committed))

    def committed_offsets(self, topic, partitions):
        return self.committed

    def watermarks(self, topic, partition):
        return self.low, self.high

    def poll(self, timeout):
        self.polls.append(timeout)
        if not self.records:
            self.stop.set()
            return None
        event = self.records.popleft()
        if event == "lost":
            self.revoke()
            self.starts = {}
            return None
        if isinstance(event, Exception):
            raise event
        return event

    def owns(self, topic, partitions):
        return not self.lose and partitions <= self.starts.keys()

    def commit(self, record):
        self.before_commit()
        self.commits.append((record.partition, record.offset + 1))
        return record.offset + 1

    def close(self):
        self.closed = True


def setup(repo, records=(), committed=None, **overrides):
    stop = Event()
    consumer = FakeConsumer(stop, records, committed)
    admin = Mock()
    admin.topic_identity.return_value = IDENTITY
    settings = Settings(_env_file=None, **{
        "kafka_raw_topic": TOPIC, "raw_worker_cluster_id": STREAM.cluster_id,
        "raw_worker_topic_id": STREAM.topic_incarnation, "raw_worker_allow_bootstrap": True, **overrides,
    })
    factory = Mock(return_value=consumer)
    worker = RawConsumerWorker(settings, repo, consumer_factory=factory, admin=admin)
    return worker, consumer, admin, factory, stop


def test_rc01_verified_stream_before_consumer_creation_and_shutdown(repo):
    worker, consumer, admin, factory, stop = setup(repo)
    factory.side_effect = lambda: consumer if admin.topic_identity.call_count == 1 else pytest.fail("Not verified")
    worker.run(stop)
    assert consumer.starts == {1: 0}
    assert consumer.closed
    assert admin.topic_identity.call_count == 2


@pytest.mark.parametrize("mode", ["missing_pin", "metadata_unavailable", "incarnation"])
def test_rc02_rc03_unverified_stream_never_consumes(repo, mode):
    worker, _, admin, factory, stop = setup(repo, **({"raw_worker_topic_id": None} if mode == "missing_pin" else {}))
    if mode == "metadata_unavailable":
        admin.topic_identity.side_effect = KafkaAdapterError("synthetic native message")
    if mode == "incarnation":
        admin.topic_identity.return_value = replace(IDENTITY, topic_id="recreated")
    with pytest.raises(WorkerStopped, match="cluster and topic IDs|unavailable|identity changed"):
        worker.run(stop)
    factory.assert_not_called()


def test_rc03_identity_rechecked_before_archiving(repo, database, provisioned):
    record, _ = delivery(provisioned[2])
    worker, consumer, admin, _, stop = setup(repo, [record])
    admin.topic_identity.side_effect = [IDENTITY, IDENTITY, replace(IDENTITY, topic_id="recreated")]
    with pytest.raises(WorkerStopped, match="identity changed"):
        worker.run(stop)
    assert consumer.closed and not consumer.commits
    assert counts(database) == [0, 0, 0, 0]


def test_rc04_to_rc20_batch_results_and_offsets(repo, database, provisioned):
    context = provisioned[2]
    first, _ = delivery(context, offset=0)
    dup, _ = delivery(context, offset=3)
    conflict, _ = delivery(context, offset=4, raw=b"changed")
    malformed = KafkaRecord(TOPIC, 1, 5, None, b"\xff", (("x", None),))
    tombstone = replace(malformed, offset=6, value=None)
    invalid, _ = delivery(context, offset=7)
    invalid = replace(invalid, value=invalid.value.replace(b'"payload_sha256":"', b'"payload_sha256":"0'))
    wrong_key = replace(first, offset=8, key=b"wrong")
    bad_source, _ = delivery(context.model_copy(update={"binding_id": context.credential_id}), offset=9)
    other, _ = delivery(context, offset=2, message_id="other")
    other = replace(other, partition=2)
    events = [first, dup, conflict, malformed, tombstone, invalid, wrong_key, bad_source, other]
    worker, consumer, _, _, stop = setup(repo, events, {1: None, 2: None})
    consumer.before_commit = lambda: (
        counts(database) == [2, 9, 6, 2] or pytest.fail("Commit occurred before SQLite was visible")
    )
    worker.run(stop)
    assert worker.stats == {"ARCHIVED": 2, "DUPLICATE": 1, "QUARANTINED": 6}
    assert consumer.commits == [(1, 10), (2, 3)]
    assert consumer.closed and 0 < max(consumer.polls) <= 0.2
    with repo.read() as reader:
        assert reader.get_by_message(context.client_id, "fixture-message").raw_payload == RAW
        assert len(reader.list_pending()) == 2
        for record, expected in zip(events[2:8], (
            QuarantineReason.MESSAGE_ID_CONFLICT, QuarantineReason.MALFORMED_ENVELOPE,
            QuarantineReason.MALFORMED_ENVELOPE, QuarantineReason.MALFORMED_ENVELOPE,
            QuarantineReason.INVALID_PARTITION_KEY, QuarantineReason.INVALID_SOURCE_CONTEXT,
        ), strict=True):
            receipt = reader.get_receipt(KafkaCoordinates(
                stream=STREAM, topic=TOPIC, partition=record.partition, offset=record.offset,
            ))
            evidence = reader.get_quarantine(receipt.receipt_id)
            assert evidence.reason is expected and evidence.value_bytes == record.value


@pytest.mark.parametrize("table", ["raw_processing_state", "raw_quarantine"])
def test_rc15_rc16_sqlite_failure_rolls_back_previous_records_in_batch(repo, database, provisioned, table):
    with database.connect(immediate=True) as conn:
        conn.execute(f"""CREATE TRIGGER fail BEFORE INSERT ON {table}
                      WHEN (SELECT count(*) FROM raw_delivery_receipts) = 2
                      BEGIN SELECT RAISE(ABORT, 'synthetic hidden evidence'); END""")
    first, _ = delivery(provisioned[2])
    second, _ = delivery(provisioned[2], offset=1, message_id="second")
    if table == "raw_quarantine":
        second = replace(second, value=None)
    worker, consumer, _, _, stop = setup(repo, [first, second, None])
    with pytest.raises(RawIntegrityError, match="^raw_storage_constraint_violation$"):
        worker.run(stop)
    assert not consumer.commits and consumer.closed
    assert counts(database) == [0, 0, 0, 0]
    assert worker.stats["batch_failure"] == 1


@pytest.mark.parametrize("mutate", [False, True])
def test_rc07_rc17_redelivery_or_integrity_error(repo, database, provisioned, mutate):
    context = provisioned[2]
    first, envelope = delivery(context, offset=0)
    seed, prior = delivery(context, offset=1)
    repo.persist_validated(STREAM, first, envelope)
    saved = repo.persist_validated(STREAM, seed, prior)
    record = replace(seed, headers=(("changed", None),)) if mutate else seed
    worker, consumer, _, _, stop = setup(repo, [record], {1: 1})
    if mutate:
        with pytest.raises(TransportIntegrityError):
            worker.run(stop)
        assert consumer.commits == []
    else:
        worker.run(stop)
        assert worker.stats["ALREADY_PERSISTED"] == 1 and consumer.commits == [(1, 2)]
    with repo.read() as reader:
        assert reader.get_receipt(saved.receipt.coordinates) == saved.receipt
    assert counts(database) == [1, 2, 0, 1]


@pytest.mark.parametrize(("offset", "bootstrap", "low", "error"), [
    (None, False, 0, "Missing Kafka offset"), (None, True, 3, "Missing Kafka offset"),
    (1, True, 3, "retention gap"), (101, True, 0, "out of range"), (1, True, 0, "no matching durable"),
])
def test_rc21_offset_bootstrap_and_retention_policy(repo, offset, bootstrap, low, error):
    worker, consumer, _, _, stop = setup(repo, committed={1: offset}, raw_worker_allow_bootstrap=bootstrap)
    consumer.low = low
    with pytest.raises(WorkerStopped, match=error):
        worker.run(stop)
    assert not consumer.polls and consumer.closed and not consumer.commits


def test_rc21_missing_offset_with_local_history_is_not_first_run(repo, provisioned):
    record, envelope = delivery(provisioned[2])
    repo.persist_validated(STREAM, record, envelope)
    worker, _, _, _, stop = setup(repo)
    with pytest.raises(WorkerStopped, match="explicit recovery"):
        worker.run(stop)


def test_rc21_native_out_of_range_is_not_reset(repo):
    worker, consumer, _, _, stop = setup(repo, [KafkaOffsetUnavailable("synthetic")])
    with pytest.raises(WorkerStopped, match="offset unavailable"):
        worker.run(stop)
    assert consumer.polls and consumer.closed and not consumer.commits


def test_rc22_rc28_unconfirmed_commit_keeps_durable_rows_and_stops(repo, database, provisioned, caplog):
    first, _ = delivery(provisioned[2])
    worker, consumer, _, _, stop = setup(repo, [first, None, first])
    error_secret = "synthetic-native-detail-must-not-leak"
    consumer.before_commit = Mock(side_effect=KafkaAdapterError(error_secret))
    with pytest.raises(WorkerStopped, match="commit outcome unconfirmed") as failure:
        worker.run(stop)
    assert worker.stats["offset_commit_failure"] == 1
    assert counts(database) == [1, 1, 0, 1] and len(consumer.polls) == 2 and consumer.closed
    for hidden in (error_secret, RAW.hex(), provisioned[1].api_key.get_secret_value()):
        assert hidden not in caplog.text and hidden not in str(failure.value)


def test_rc24_revocation_during_poll_discards_uncommitted_batch(repo, database, provisioned):
    record, _ = delivery(provisioned[2])
    worker, consumer, _, _, stop = setup(repo, [record, "lost"])
    with pytest.raises(WorkerStopped, match="assignment changed"):
        worker.run(stop)
    assert not consumer.commits and consumer.closed
    assert counts(database) == [0, 0, 0, 0]


def test_rc24_ownership_loss_after_sqlite_commit_prevents_offset_commit(repo, database, provisioned):
    record, _ = delivery(provisioned[2])
    worker, consumer, _, _, stop = setup(repo, [record])
    consumer.owns = Mock(side_effect=[True, False])
    with pytest.raises(WorkerStopped, match="ownership"):
        worker.run(stop)
    assert counts(database) == [1, 1, 0, 1] and not consumer.commits


def test_rc19_rc22_later_partition_commit_error_cannot_undo_confirmed_prefix(repo, database, provisioned):
    first, _ = delivery(provisioned[2])
    second, _ = delivery(provisioned[2], message_id="second")
    third, _ = delivery(provisioned[2], message_id="third")
    worker, consumer, _, _, stop = setup(
        repo, [replace(first, partition=0), second, replace(third, partition=2)], {0: None, 1: None, 2: None},
    )
    consumer.before_commit = Mock(side_effect=[None, KafkaAdapterError("redacted native error")])
    with pytest.raises(WorkerStopped, match="commit outcome unconfirmed"):
        worker.run(stop)
    assert consumer.commits == [(0, 1)]
    assert counts(database) == [3, 3, 0, 3]
    assert consumer.before_commit.call_count == 2


def test_rc12_rc13_rc23_underfilled_batch_at_deadline_finishes_on_stop(repo, database, provisioned):
    first, _ = delivery(provisioned[2])
    second, _ = delivery(provisioned[2], offset=1, message_id="second")
    worker, consumer, _, _, stop = setup(repo, [first, second])
    time = [0.0]
    worker._clock = lambda: time[0]
    poll = consumer.poll

    def simulated_poll(timeout):
        record = poll(timeout)
        time[0] += timeout if record is None else 0.01
        return record

    consumer.poll = simulated_poll
    consumer.before_commit = lambda: (
        stop.is_set() and time[0] == pytest.approx(0.21) and counts(database) == [2, 2, 0, 2]
    ) or pytest.fail("Underfilled batch did not wait or was not durable")
    worker.run(stop)
    assert consumer.commits == [(1, 2)] and consumer.closed
