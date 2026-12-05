from concurrent.futures import ThreadPoolExecutor
from threading import Condition, Event, get_ident
from time import monotonic
from types import SimpleNamespace

import pytest
from confluent_kafka import KafkaError
from pydantic import ValidationError

from soc_graphrag.core.config import Settings
from soc_graphrag.infrastructure.kafka.coordinator import (
    CoordinatorState,
    ProducerCoordinator,
    ProducerError,
    ProducerErrorCode,
    ShutdownIncomplete,
    SubmissionState,
)
from soc_graphrag.infrastructure.kafka.errors import (
    KafkaAdapterError,
    KafkaBufferFull,
    KafkaDeliveryError,
    KafkaShutdownTimeout,
)
from soc_graphrag.infrastructure.kafka.producer import Delivery, DeliveryMetadata

TOPIC = "synthetic"


class FakeProducer:
    """Only poll completes pending requests. The test chooses their completion order."""

    def __init__(self):
        self.changed = Condition()
        self.owner = None
        self.calls = []
        self.records = []
        self.pending = {}
        self.ready = []
        self.full = False
        self.enqueue_error = None
        self.crash = False
        self.close_gate = Event()
        self.close_gate.set()

    def _call(self, operation):
        self.calls.append((operation, get_ident()))
        assert get_ident() == self.owner
        self.changed.notify_all()

    def create(self):
        with self.changed:
            self.owner = get_ident()
            self._call("create")
        return self

    def enqueue(self, topic, key, value):
        with self.changed:
            self._call("enqueue")
            offset = len(self.records)
            self.records.append((topic, key, value))
            if self.full:
                raise KafkaBufferFull("synthetic buffer full")
            if self.enqueue_error is not None:
                raise self.enqueue_error
            handle = Delivery(self)
            self.pending[offset] = handle
            return handle

    def poll(self, timeout_s):
        with self.changed:
            self._call("poll")
            self.changed.wait_for(lambda: self.ready or self.crash, timeout_s)
            if self.crash:
                raise RuntimeError("synthetic worker failure")
            ready, self.ready = self.ready, []
            for offset, error in ready:
                handle = self.pending.pop(offset)
                topic = self.records[offset][0]
                handle._complete(error, SimpleNamespace(topic=lambda: topic, partition=lambda: 2, offset=lambda: offset))
            return len(ready)

    def delivery_result(self, delivery):
        with self.changed:
            self._call("result")
            if delivery._error is not None:
                raise KafkaDeliveryError("synthetic callback error")
            return delivery._metadata

    def close(self, timeout_s):
        with self.changed:
            self._call("close")
        # Can model an owner that is still in a native call after the caller's deadline.
        assert self.close_gate.wait(2)
        if self.pending:
            raise KafkaShutdownTimeout(len(self.pending))

    def after_calls(self, operation, count=1):
        with self.changed:
            assert self.changed.wait_for(lambda: sum(call == operation for call, _ in self.calls) >= count, 2)

    def complete(self, offset, error=None):
        with self.changed:
            assert offset in self.pending
            self.ready.append((offset, error))
            self.changed.notify_all()


@pytest.fixture
def setup():
    coordinators = []

    def make(*, start=True, outstanding=4, in_flight=2, factory=None, wait_timeout=1):
        fake = FakeProducer()
        settings = Settings(
            _env_file=None, kafka_producer_outstanding_capacity=outstanding,
            kafka_producer_in_flight_capacity=in_flight, kafka_producer_poll_interval_s=0.003,
            kafka_producer_caller_wait_timeout_s=wait_timeout, kafka_producer_shutdown_budget_s=0.4,
        )
        coordinator = ProducerCoordinator(settings, producer_factory=fake.create if factory is None else factory)
        coordinators.append((coordinator, fake))
        if start:
            coordinator.start()
        return coordinator, fake

    yield make
    for coordinator, fake in coordinators:
        fake.close_gate.set()
        try:
            coordinator.close()
        except ProducerError:
            assert not coordinator.health().thread_alive


def _expect(code, call, *args):
    with pytest.raises(ProducerError) as caught:
        call(*args)
    assert caught.value.code is code


def _await_state(coordinator, state):
    deadline = monotonic() + 1
    while coordinator.health().state is not state:
        assert monotonic() < deadline
        Event().wait(0.001)


def test_pc01_pc03_pc09_start_submit_metadata_and_owner(setup):
    coordinator, fake = setup(start=False)
    assert fake.calls == []
    _expect(ProducerErrorCode.UNAVAILABLE, coordinator.submit, TOPIC, b"key", b"value")
    coordinator.start()
    submitted = coordinator.submit(TOPIC, b"key", b"value")
    fake.after_calls("enqueue")
    fake.complete(0)
    assert submitted.wait() == DeliveryMetadata(TOPIC, 2, 0)
    assert submitted.state is SubmissionState.DELIVERED
    coordinator.close()
    assert coordinator.health().state is CoordinatorState.STOPPED
    assert {owner for _, owner in fake.calls} == {fake.owner}
    assert fake.owner != get_ident()
    assert {operation for operation, _ in fake.calls} == {"create", "enqueue", "poll", "result", "close"}


def test_pc02_pc04_simultaneous_callers_get_their_own_receipts(setup):
    coordinator, fake = setup(outstanding=6, in_flight=3)
    with ThreadPoolExecutor(max_workers=6) as pool:
        jobs = [pool.submit(lambda value: coordinator.submit(TOPIC, b"same-key", value).wait(), bytes([i]))
                for i in range(6)]
        fake.after_calls("enqueue", 3)
        assert coordinator.health().pending == 3
        assert len(fake.records) == 3
        for offset in (2, 0, 1):
            fake.complete(offset)
        fake.after_calls("enqueue", 6)
        for offset in (5, 4, 3):
            fake.complete(offset)
        for i, job in enumerate(jobs):
            receipt = job.result(timeout=2)
            assert fake.records[receipt.offset] == (TOPIC, b"same-key", bytes([i]))
            assert receipt.partition == 2
    assert not any(call == "close" for call, _ in fake.calls)
    coordinator.close()


def test_pc05_pc06_pc07_capacity_covers_pending_and_queued(setup):
    coordinator, fake = setup(outstanding=2, in_flight=1)
    first = coordinator.submit(TOPIC, b"key", b"first")
    fake.after_calls("enqueue")
    second = coordinator.submit(TOPIC, b"key", b"second")
    assert second.state is SubmissionState.QUEUED
    _expect(ProducerErrorCode.CAPACITY, coordinator.submit, TOPIC, b"key", b"rejected")
    fake.complete(0)
    first.wait()
    third = coordinator.submit(TOPIC, b"key", b"third")
    fake.after_calls("enqueue", 2)
    _expect(ProducerErrorCode.CAPACITY, coordinator.submit, TOPIC, b"key", b"rejected")
    fake.complete(1)
    second.wait()
    fake.after_calls("enqueue", 3)
    fake.complete(2)
    third.wait()
    assert [value for _, _, value in fake.records] == [b"first", b"second", b"third"]
    assert coordinator.health().queued == coordinator.health().pending == 0


def test_pc08_native_buffer_full_is_terminal_and_never_retried(setup):
    coordinator, fake = setup(outstanding=1, in_flight=1)
    fake.full = True
    request = coordinator.submit(TOPIC, b"key", b"first")
    _expect(ProducerErrorCode.NATIVE_BUFFER_FULL, request.wait)
    assert request.state is SubmissionState.NOT_ENQUEUED
    fake.after_calls("poll", 3)
    assert len(fake.records) == 1
    fake.full = False
    next_request = coordinator.submit(TOPIC, b"key", b"second")
    fake.after_calls("enqueue", 2)
    fake.complete(1)
    assert next_request.wait().offset == 1


def test_pc10_callback_error_is_terminal_without_success(setup):
    coordinator, fake = setup(outstanding=1, in_flight=1)
    submitted = coordinator.submit(TOPIC, b"key", b"data")
    fake.after_calls("enqueue")
    fake.complete(0, KafkaError(KafkaError._MSG_TIMED_OUT))
    _expect(ProducerErrorCode.DELIVERY_ERROR, submitted.wait)
    assert submitted.state is SubmissionState.DELIVERY_ERROR
    assert coordinator.health().pending == 0


def test_pc11_pc12_pc13_caller_timeout_and_idle_poll_preserve_late_success(setup):
    coordinator, fake = setup(outstanding=1, in_flight=1)
    fake.after_calls("poll", 2)
    submitted = coordinator.submit(TOPIC, b"key", b"value")
    fake.after_calls("enqueue")
    _expect(ProducerErrorCode.CALLER_TIMEOUT, submitted.wait, 0)
    assert submitted.state is SubmissionState.ENQUEUED
    _expect(ProducerErrorCode.CAPACITY, coordinator.submit, TOPIC, b"key", b"blocked")
    fake.complete(0)
    assert submitted.wait().offset == 0
    assert len(fake.records) == 1


def test_pc11_queued_caller_timeout_also_has_unknown_outcome(setup):
    coordinator, fake = setup(in_flight=1)
    first = coordinator.submit(TOPIC, b"key", b"first")
    fake.after_calls("enqueue")
    queued = coordinator.submit(TOPIC, b"key", b"queued")
    assert queued.state is SubmissionState.QUEUED
    _expect(ProducerErrorCode.CALLER_TIMEOUT, queued.wait, 0)
    fake.complete(0)
    assert first.wait().offset == 0
    fake.after_calls("enqueue", 2)
    fake.complete(1)
    assert queued.wait().offset == 1


def test_pc14_pc15_close_races_submit_and_drains_accepted_work(setup):
    coordinator, fake = setup(in_flight=1)
    first = coordinator.submit(TOPIC, b"key", b"first")
    fake.after_calls("enqueue")
    second = coordinator.submit(TOPIC, b"key", b"second")
    with ThreadPoolExecutor(max_workers=2) as pool:
        closing = pool.submit(coordinator.close)
        _await_state(coordinator, CoordinatorState.DRAINING)
        submit = pool.submit(coordinator.submit, TOPIC, b"key", b"too late")
        _expect(ProducerErrorCode.UNAVAILABLE, submit.result, 1)
        fake.complete(0)
        fake.after_calls("enqueue", 2)
        fake.complete(1)
        closing.result(timeout=2)
    assert (first.wait().offset, second.wait().offset) == (0, 1)
    assert coordinator.health().state is CoordinatorState.STOPPED
    assert not coordinator.health().thread_alive


def test_pc16_shutdown_incomplete_reports_live_and_abandoned_counts(setup):
    coordinator, fake = setup(in_flight=1)
    pending = coordinator.submit(TOPIC, b"key", b"pending")
    fake.after_calls("enqueue")
    queued = coordinator.submit(TOPIC, b"key", b"queued")
    fake.close_gate.clear()
    with pytest.raises(ShutdownIncomplete) as live:
        coordinator.close(0.025)
    assert live.value.health.thread_alive
    assert live.value.health.state is CoordinatorState.DRAINING
    assert (live.value.health.queued, live.value.health.pending) == (1, 1)
    fake.after_calls("close")
    fake.close_gate.set()
    _expect(ProducerErrorCode.SHUTDOWN_OUTCOME_UNKNOWN, pending.wait)
    _expect(ProducerErrorCode.NOT_ENQUEUED, queued.wait)
    with pytest.raises(ShutdownIncomplete) as completed:
        coordinator.close()
    assert completed.value.health.state is CoordinatorState.FAILED
    assert not completed.value.health.thread_alive
    assert (completed.value.health.queued, completed.value.health.pending) == (1, 1)


def test_pc17_worker_failure_signals_waiters_and_rejects_more_work(setup):
    coordinator, fake = setup(in_flight=1)
    pending = coordinator.submit(TOPIC, b"key", b"pending")
    fake.after_calls("enqueue")
    queued = coordinator.submit(TOPIC, b"key", b"queued")
    with fake.changed:
        fake.crash = True
        fake.changed.notify_all()
    _expect(ProducerErrorCode.WORKER_OUTCOME_UNKNOWN, pending.wait)
    _expect(ProducerErrorCode.NOT_ENQUEUED, queued.wait)
    _expect(ProducerErrorCode.UNAVAILABLE, coordinator.submit, TOPIC, b"key", b"rejected")
    assert coordinator.health().state is CoordinatorState.FAILED


def test_failed_factory_never_accepts_submissions(setup):
    def fail():
        raise RuntimeError("synthetic initialization failure")

    coordinator, _ = setup(start=False, factory=fail)
    _expect(ProducerErrorCode.WORKER_FAILED, coordinator.start)
    _expect(ProducerErrorCode.UNAVAILABLE, coordinator.submit, TOPIC, b"key", b"data")


def test_start_timeout_keeps_submission_closed_and_does_not_abandon_owner(setup):
    factory_entered, release_factory = Event(), Event()
    adapter = FakeProducer()

    def slow_factory():
        factory_entered.set()
        assert release_factory.wait(2)
        return adapter.create()

    coordinator, _ = setup(start=False, factory=slow_factory, wait_timeout=0.04)
    with ThreadPoolExecutor(max_workers=1) as pool:
        starting = pool.submit(coordinator.start)
        try:
            assert factory_entered.wait(1)
            _expect(ProducerErrorCode.UNAVAILABLE, coordinator.submit, TOPIC, b"key", b"data")
            _expect(ProducerErrorCode.START_TIMEOUT, starting.result, 1)
            assert coordinator.health().state is CoordinatorState.DRAINING
            assert coordinator.health().thread_alive
        finally:
            release_factory.set()
    coordinator.close()
    assert coordinator.health().state is CoordinatorState.STOPPED
    assert adapter.records == []
    assert [operation for operation, _ in adapter.calls] == ["create", "close"]


def test_unconfirmed_native_enqueue_error_reports_unknown_and_hides_details(setup):
    coordinator, fake = setup(outstanding=1, in_flight=1)
    fake.enqueue_error = KafkaAdapterError("Synthetic input must not be exposed")
    submitted = coordinator.submit(TOPIC, b"key", b"value")
    with pytest.raises(ProducerError, match="^enqueue_outcome_unknown$") as caught:
        submitted.wait()
    assert "Synthetic input" not in repr(caught.value)
    assert submitted.state is SubmissionState.UNKNOWN
    assert coordinator.health().pending == 0


@pytest.mark.parametrize("values", [
    {"kafka_producer_outstanding_capacity": 0}, {"kafka_producer_in_flight_capacity": 0},
    {"kafka_producer_outstanding_capacity": 4, "kafka_producer_in_flight_capacity": 5},
    {"kafka_producer_poll_interval_s": float("inf")}, {"kafka_producer_caller_wait_timeout_s": 0},
    {"kafka_producer_shutdown_budget_s": -1},
])
def test_invalid_coordinator_settings_are_rejected(values):
    with pytest.raises(ValidationError):
        Settings(_env_file=None, **values)
