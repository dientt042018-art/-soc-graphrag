from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import StrEnum
from threading import Condition, Thread
from time import monotonic
from typing import Protocol

from soc_graphrag.core.config import Settings

from .errors import (
    KafkaAdapterError,
    KafkaBufferFull,
    KafkaDeliveryError,
    KafkaShutdownTimeout,
    finite_timeout,
)
from .producer import Delivery, DeliveryMetadata, KafkaProducer


class CoordinatorState(StrEnum):
    NEW = "new"
    STARTING = "starting"
    RUNNING = "running"
    DRAINING = "draining"
    STOPPED = "stopped"
    FAILED = "failed"


class SubmissionState(StrEnum):
    QUEUED = "queued"
    ENQUEUEING = "enqueueing"
    ENQUEUED = "enqueued"
    DELIVERED = "delivered"
    DELIVERY_ERROR = "delivery_error"
    NOT_ENQUEUED = "not_enqueued"
    UNKNOWN = "unknown"


class ProducerErrorCode(StrEnum):
    UNAVAILABLE = "coordinator_unavailable"
    CAPACITY = "outstanding_capacity_reached"
    NATIVE_BUFFER_FULL = "native_buffer_full_not_enqueued"
    NOT_ENQUEUED = "accepted_but_not_enqueued"
    ENQUEUE_UNKNOWN = "enqueue_outcome_unknown"
    DELIVERY_ERROR = "delivery_callback_error"
    CALLER_TIMEOUT = "caller_timeout_outcome_unknown"
    START_TIMEOUT = "coordinator_start_timeout"
    WORKER_FAILED = "coordinator_worker_failed"
    WORKER_OUTCOME_UNKNOWN = "worker_failure_outcome_unknown"
    SHUTDOWN_OUTCOME_UNKNOWN = "shutdown_outcome_unknown"
    SHUTDOWN_INCOMPLETE = "shutdown_incomplete"


class ProducerError(RuntimeError):
    def __init__(self, code: ProducerErrorCode) -> None:
        self.code = code
        super().__init__(code.value)


@dataclass(frozen=True, slots=True)
class CoordinatorHealth:
    state: CoordinatorState
    queued: int
    pending: int
    thread_alive: bool


class ShutdownIncomplete(ProducerError):
    def __init__(self, health: CoordinatorHealth) -> None:
        self.health = health
        super().__init__(ProducerErrorCode.SHUTDOWN_INCOMPLETE)

    def __str__(self) -> str:
        return f"{self.code}: queued={self.health.queued}, pending={self.health.pending}"


class Producer(Protocol):
    def enqueue(self, topic: str, key: bytes, value: bytes) -> Delivery: ...
    def poll(self, timeout_s: float) -> int: ...
    def delivery_result(self, delivery: Delivery) -> DeliveryMetadata | None: ...
    def close(self, timeout_s: float) -> None: ...


class Submission:
    """One accepted request. Waiting does not mutate or cancel its delivery."""

    def __init__(self, condition: Condition, wait_timeout_s: float) -> None:
        self._condition = condition
        self._wait_timeout_s = wait_timeout_s
        self._state = SubmissionState.QUEUED
        self._result: DeliveryMetadata | ProducerErrorCode | None = None

    @property
    def state(self) -> SubmissionState:
        with self._condition:
            return self._state

    def wait(self, timeout_s: float | None = None) -> DeliveryMetadata:
        timeout = self._wait_timeout_s if timeout_s is None else finite_timeout(timeout_s)
        deadline = monotonic() + timeout
        with self._condition:
            while self._result is None:
                remaining = deadline - monotonic()
                if remaining <= 0:
                    raise ProducerError(ProducerErrorCode.CALLER_TIMEOUT)
                self._condition.wait(min(remaining, self._wait_timeout_s))
            result = self._result
        if isinstance(result, ProducerErrorCode):
            raise ProducerError(result)
        return result


@dataclass(frozen=True, slots=True)
class _Request:
    submission: Submission
    topic: str = field(repr=False)
    key: bytes = field(repr=False)
    value: bytes = field(repr=False)


class ProducerCoordinator:
    """Own one poll-based Kafka producer and bound queued plus active work."""

    def __init__(self, settings: Settings, *, producer_factory: Callable[[], Producer] | None = None) -> None:
        self._factory = producer_factory if producer_factory is not None else lambda: KafkaProducer(settings)
        self._outstanding_capacity = settings.kafka_producer_outstanding_capacity
        self._in_flight_capacity = settings.kafka_producer_in_flight_capacity
        self._poll_interval_s = settings.kafka_producer_poll_interval_s
        self._wait_timeout_s = settings.kafka_producer_caller_wait_timeout_s
        self._shutdown_budget_s = settings.kafka_producer_shutdown_budget_s
        self._condition = Condition()
        self._queue: deque[_Request] = deque()
        self._active: dict[Submission, Delivery | None] = {}
        self._thread: Thread | None = None
        self._state = CoordinatorState.NEW
        self._shutdown_deadline: float | None = None
        self._unresolved: tuple[int, int] | None = None

    def health(self) -> CoordinatorHealth:
        with self._condition:
            alive = self._thread is not None and self._thread.is_alive()
            state = self._state
            if state is CoordinatorState.DRAINING and not alive:
                state = CoordinatorState.STOPPED
            queued, pending = self._unresolved or (len(self._queue), len(self._active))
            return CoordinatorHealth(state, queued, pending, alive)

    def start(self) -> None:
        deadline = monotonic() + self._wait_timeout_s
        with self._condition:
            if self._state is CoordinatorState.NEW:
                self._state = CoordinatorState.STARTING
                self._thread = Thread(target=self._run, name="kafka-producer-owner", daemon=True)
                try:
                    self._thread.start()
                except RuntimeError:
                    self._state = CoordinatorState.FAILED
                    self._thread = None
                    raise ProducerError(ProducerErrorCode.WORKER_FAILED) from None
            while self._state is CoordinatorState.STARTING:
                remaining = deadline - monotonic()
                if remaining <= 0:
                    self._begin_drain(deadline)
                    raise ProducerError(ProducerErrorCode.START_TIMEOUT)
                self._condition.wait(remaining)
            if self._state is CoordinatorState.FAILED:
                raise ProducerError(ProducerErrorCode.WORKER_FAILED)
            if self._state is not CoordinatorState.RUNNING:
                raise ProducerError(ProducerErrorCode.UNAVAILABLE)

    def submit(self, topic: str, key: bytes, value: bytes) -> Submission:
        if not isinstance(topic, str) or not topic or not isinstance(key, bytes) or not isinstance(value, bytes):
            raise TypeError("Kafka submission requires a topic and bytes key/value")
        with self._condition:
            if self._state is not CoordinatorState.RUNNING:
                raise ProducerError(ProducerErrorCode.UNAVAILABLE)
            if len(self._queue) + len(self._active) >= self._outstanding_capacity:
                raise ProducerError(ProducerErrorCode.CAPACITY)
            submission = Submission(self._condition, self._wait_timeout_s)
            self._queue.append(_Request(submission, topic, key, value))
            return submission

    def close(self, timeout_s: float | None = None) -> None:
        budget = self._shutdown_budget_s if timeout_s is None else min(finite_timeout(timeout_s), self._shutdown_budget_s)
        deadline = monotonic() + budget
        with self._condition:
            if self._state is CoordinatorState.NEW:
                self._state = CoordinatorState.STOPPED
                return
            if self._state in (CoordinatorState.STARTING, CoordinatorState.RUNNING):
                self._begin_drain(deadline)
            thread = self._thread
        if thread is not None:
            thread.join(max(0.0, deadline - monotonic()))
        snapshot = self.health()
        if snapshot.thread_alive or self._unresolved is not None:
            raise ShutdownIncomplete(snapshot)
        if snapshot.state is CoordinatorState.FAILED:
            raise ProducerError(ProducerErrorCode.WORKER_FAILED)

    def _begin_drain(self, deadline: float) -> None:
        self._state = CoordinatorState.DRAINING
        self._shutdown_deadline = deadline
        self._condition.notify_all()

    def _take(self) -> _Request | None:
        with self._condition:
            if (not self._queue or len(self._active) >= self._in_flight_capacity
                    or self._shutdown_deadline is not None and monotonic() >= self._shutdown_deadline):
                return None
            request = self._queue.popleft()
            request.submission._state = SubmissionState.ENQUEUEING
            self._active[request.submission] = None
            return request

    def _enqueue(self, producer: Producer, request: _Request) -> None:
        submission = request.submission
        try:
            delivery = producer.enqueue(request.topic, request.key, request.value)
        except KafkaBufferFull:
            self._finish(submission, SubmissionState.NOT_ENQUEUED, ProducerErrorCode.NATIVE_BUFFER_FULL)
        except KafkaAdapterError:
            self._finish(submission, SubmissionState.UNKNOWN, ProducerErrorCode.ENQUEUE_UNKNOWN)
        else:
            with self._condition:
                self._active[submission] = delivery
                submission._state = SubmissionState.ENQUEUED

    def _finish(
        self, submission: Submission, state: SubmissionState, result: DeliveryMetadata | ProducerErrorCode,
    ) -> None:
        with self._condition:
            del self._active[submission]
            submission._result = result
            submission._state = state
            self._condition.notify_all()

    def _collect(self, producer: Producer) -> None:
        with self._condition:
            active = tuple(self._active.items())
        for submission, delivery in active:
            if delivery is None or not delivery.done:
                continue
            try:
                receipt = producer.delivery_result(delivery)
            except KafkaDeliveryError:
                self._finish(submission, SubmissionState.DELIVERY_ERROR, ProducerErrorCode.DELIVERY_ERROR)
            else:
                if receipt is not None:
                    self._finish(submission, SubmissionState.DELIVERED, receipt)

    def _serve(self, producer: Producer) -> None:
        while True:
            # Bound the batch even if every enqueue is rejected and slots are immediately reused.
            for _ in range(self._in_flight_capacity):
                request = self._take()
                if request is None:
                    break
                self._enqueue(producer, request)
            with self._condition:
                timeout = self._poll_interval_s
                if self._shutdown_deadline is not None:
                    remaining = self._shutdown_deadline - monotonic()
                    if remaining <= 0 or not (self._queue or self._active):
                        return
                    timeout = min(timeout, remaining)
            producer.poll(timeout)
            self._collect(producer)

    def _fail(self, outcome: ProducerErrorCode, *, shutdown_pending: int | None = None) -> None:
        with self._condition:
            if shutdown_pending is not None:
                pending = max(shutdown_pending, len(self._active))
                if self._queue or pending:
                    self._unresolved = (len(self._queue), pending)
            self._state = CoordinatorState.FAILED
            while self._queue:
                submission = self._queue.popleft().submission
                submission._state = SubmissionState.NOT_ENQUEUED
                submission._result = ProducerErrorCode.NOT_ENQUEUED
            for submission in self._active:
                submission._state = SubmissionState.UNKNOWN
                submission._result = outcome
            self._active.clear()
            self._condition.notify_all()

    def _close_producer(self, producer: Producer) -> None:
        with self._condition:
            timeout = (self._shutdown_budget_s if self._shutdown_deadline is None
                       else max(0.0, self._shutdown_deadline - monotonic()))
        native_pending = 0
        try:
            producer.close(timeout)
        except KafkaShutdownTimeout as exc:
            native_pending = exc.pending
        self._collect(producer)
        with self._condition:
            if self._queue or self._active or native_pending:
                self._fail(ProducerErrorCode.SHUTDOWN_OUTCOME_UNKNOWN, shutdown_pending=native_pending)

    def _run(self) -> None:
        producer = None
        try:
            producer = self._factory()
            with self._condition:
                if self._state is CoordinatorState.STARTING:
                    self._state = CoordinatorState.RUNNING
                    self._condition.notify_all()
            self._serve(producer)
        except BaseException:
            self._fail(ProducerErrorCode.WORKER_OUTCOME_UNKNOWN)
        finally:
            if producer is not None:
                try:
                    self._close_producer(producer)
                except BaseException:
                    self._fail(ProducerErrorCode.SHUTDOWN_OUTCOME_UNKNOWN, shutdown_pending=0)
