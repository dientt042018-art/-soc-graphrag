from enum import StrEnum


class RawPersistenceError(RuntimeError):
    """Public storage failures use fixed messages without evidence or native errors."""


class IntegrityCode(StrEnum):
    INVALID_TRANSPORT = "invalid_transport_record"
    INVALID_ENVELOPE = "invalid_raw_envelope"
    SOURCE_CONTEXT = "invalid_source_context"
    PARTITION_KEY = "invalid_partition_key"
    CONSTRAINT = "raw_storage_constraint_violation"
    STORED_DATA = "invalid_stored_raw_data"
    TRANSACTION = "invalid_raw_write_transaction"


class RawIntegrityError(RawPersistenceError):
    def __init__(self, code: IntegrityCode) -> None:
        self.code = code
        super().__init__(code.value)


class TransportIntegrityError(RawPersistenceError):
    """The existing receipt is preserved. The caller must stop without committing the offset."""

    def __init__(self) -> None:
        super().__init__("kafka_coordinate_fingerprint_mismatch")


class RawStorageUnavailable(RawPersistenceError):
    def __init__(self) -> None:
        super().__init__("raw_storage_unavailable")
