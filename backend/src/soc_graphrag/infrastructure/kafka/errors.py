from math import isfinite

from confluent_kafka import KafkaError, KafkaException


class KafkaAdapterError(RuntimeError):
    def __init__(self, message: str, error: KafkaError | None = None) -> None:
        super().__init__(message)
        self.error = error


class BrokerUnavailable(KafkaAdapterError):
    pass


class TopicUnavailable(KafkaAdapterError):
    pass


class KafkaTimeout(KafkaAdapterError):
    pass


class KafkaBufferFull(KafkaAdapterError):
    """The producer did not enqueue this message."""


class KafkaDeliveryError(KafkaAdapterError):
    """The native delivery callback did not confirm success."""


class KafkaDeliveryTimeout(KafkaTimeout):
    """The caller stopped waiting and the delivery outcome is still unknown."""


class KafkaShutdownTimeout(KafkaTimeout):
    def __init__(self, pending: int) -> None:
        super().__init__(f"Producer shutdown timed out with {pending} message(s) still pending")
        self.pending = pending


class KafkaOffsetUnavailable(KafkaAdapterError):
    """The requested or stored offset cannot be used without an explicit starting offset."""


def finite_timeout(timeout_s: float) -> float:
    if not isfinite(timeout_s) or timeout_s < 0:
        raise ValueError("Kafka timeout must be finite and nonnegative")
    return timeout_s


def operation_error(operation: str, error: KafkaError) -> KafkaAdapterError:
    code = error.code()
    message = f"{operation} failed ({error.name()})"
    if code in (KafkaError._TIMED_OUT, KafkaError.REQUEST_TIMED_OUT):
        return KafkaTimeout(message, error)
    if code in (KafkaError._TRANSPORT, KafkaError._ALL_BROKERS_DOWN, KafkaError.BROKER_NOT_AVAILABLE):
        return BrokerUnavailable(message, error)
    if code in (KafkaError._UNKNOWN_TOPIC, KafkaError.UNKNOWN_TOPIC_OR_PART):
        return TopicUnavailable(message, error)
    if code in (KafkaError._AUTO_OFFSET_RESET, KafkaError.OFFSET_OUT_OF_RANGE):
        return KafkaOffsetUnavailable(message, error)
    return KafkaAdapterError(message, error)


def exception_error(operation: str, exc: KafkaException) -> KafkaAdapterError:
    if exc.args and isinstance(exc.args[0], KafkaError):
        return operation_error(operation, exc.args[0])
    return KafkaAdapterError(f"{operation} failed")
