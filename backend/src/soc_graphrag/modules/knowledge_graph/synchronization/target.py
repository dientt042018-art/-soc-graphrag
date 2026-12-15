"""Own one explicit graph generation and serialize writers by physical database."""

import os
from contextlib import ExitStack, contextmanager
from dataclasses import asdict, dataclass
from hashlib import sha256
from pathlib import Path
from uuid import UUID

from neo4j import Driver
from neo4j.exceptions import DriverError, Neo4jError

from soc_graphrag.infrastructure.file_lock import (
    FileLockUnavailable,
    exclusive_file_lock,
)

from .models import SyncBlocked, SyncStorageError, TargetIdentity, TargetMismatch


@dataclass(frozen=True, slots=True)
class DatabaseIdentity:
    id: str
    name: str


def sqlite_owner_pin(path: Path) -> str:
    return sha256(os.path.normcase(str(path.resolve())).encode("utf-8")).hexdigest()


def _lock_directory() -> Path:
    if os.name == "nt":
        # Resolve the shared OS folder independently of process environment or data root.
        from ctypes import create_unicode_buffer, windll

        buffer = create_unicode_buffer(260)
        if windll.shell32.SHGetFolderPathW(None, 0x23, None, 0, buffer) != 0:
            raise SyncStorageError(
                "Windows common application data folder is unavailable"
            )
        return Path(buffer.value) / "SOCGraphRAG" / "locks"
    return Path("/var/lock/soc-graphrag")


@contextmanager
def target_writer_lock(database_id: str):
    directory = _lock_directory()
    name = sha256(database_id.encode("utf-8")).hexdigest() + ".graph-sync.lock"
    # Enter and exit the lock separately from target work so I/O in the body retains its error type.
    with ExitStack() as held:
        try:
            directory.mkdir(parents=True, exist_ok=True)
            held.enter_context(exclusive_file_lock(directory / name))
        except FileLockUnavailable:
            raise SyncBlocked(
                "A graph writer is already active or its target lock is unavailable"
            ) from None
        except OSError:
            raise SyncStorageError(
                "Cannot open the shared graph writer lock directory"
            ) from None
        yield


def _identity(tx) -> DatabaseIdentity:
    row = tx.run("CALL db.info() YIELD id, name RETURN id, name").single(strict=True)
    if not row["id"] or not row["name"]:
        raise TargetMismatch("Neo4j database identity is unavailable")
    return DatabaseIdentity(row["id"], row["name"])


def _marker(tx) -> TargetIdentity | None:
    markers = tx.run(
        "MATCH (n:GraphSyncTarget) RETURN properties(n) AS binding LIMIT 2"
    ).data()
    if not markers:
        return None
    if len(markers) != 1:
        raise TargetMismatch("Neo4j has duplicate synchronization markers")
    fields = markers[0]["binding"]
    try:
        version = fields.pop("marker_version")
        if type(version) is not int or version != 1:
            raise ValueError()
        target = TargetIdentity(**fields)
        if any(
            UUID(value).version != 4
            for value in (target.target_id, target.generation, target.owner_id)
        ):
            raise ValueError()
    except (KeyError, ValueError, TypeError, AttributeError):
        raise TargetMismatch("Neo4j synchronization marker is malformed") from None
    return target


def _empty(tx) -> bool:
    return tx.run("MATCH (n) RETURN 1 AS present LIMIT 1").single() is None


class Neo4jSyncTarget:
    def __init__(self, driver: Driver, database: str) -> None:
        self.driver = driver
        self.database = database

    def _query(self, callback, *, write=False):
        try:
            with self.driver.session(database=self.database) as session:
                execute = session.execute_write if write else session.execute_read
                return execute(callback)
        except (DriverError, Neo4jError, OSError):
            raise SyncStorageError(
                "Neo4j target inspection or initialization failed"
            ) from None

    def identity(self) -> DatabaseIdentity:
        return self._query(_identity)

    def inspect(self) -> tuple[DatabaseIdentity, TargetIdentity | None, bool]:
        def read(tx):
            identity = _identity(tx)
            marker = _marker(tx)
            return identity, marker, marker is None and _empty(tx)

        return self._query(read)

    def initialize(self, expected: TargetIdentity) -> None:
        def write(tx):
            if _identity(tx) != DatabaseIdentity(
                expected.database_id, expected.database_name
            ):
                raise TargetMismatch("Neo4j database changed during initialization")
            marker = _marker(tx)
            if marker == expected:
                other = tx.run(
                    "MATCH (n) WHERE NOT n:GraphSyncTarget RETURN 1 AS present LIMIT 1"
                ).single()
                if other is None:
                    return  # Managed retry after initialization itself committed.
                raise TargetMismatch(
                    "Pending initialization cannot claim an active graph"
                )
            if marker is not None or not _empty(tx):
                raise TargetMismatch(
                    "Only an empty, unmanaged Neo4j database can be initialized"
                )
            tx.run(
                "CREATE (n:GraphSyncTarget) SET n = $marker",
                marker={"marker_version": 1, **asdict(expected)},
            ).consume()

        self._query(write, write=True)

    @staticmethod
    def assert_in_transaction(tx, expected: TargetIdentity) -> None:
        if (
            _identity(tx)
            != DatabaseIdentity(expected.database_id, expected.database_name)
            or _marker(tx) != expected
        ):
            raise TargetMismatch(
                "Neo4j target ownership or generation changed before projection"
            )
