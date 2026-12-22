import json
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from uuid import UUID, uuid4

from pydantic import UUID4, SecretStr, TypeAdapter

from soc_graphrag.infrastructure.sqlite import SQLiteDatabase

from .errors import Conflict, IntegrityViolation, NotFound, StorageError
from .models import (
    ClientCredential,
    DataSource,
    Environment,
    IngestionClient,
    NonBlank,
    ResolvedBinding,
    SourceBinding,
    SourceMetadata,
)

type Identifier = UUID | str
_ID = TypeAdapter(UUID4)
_TEXT = TypeAdapter(NonBlank)
_CREDENTIAL_COLUMNS = "credential_id, client_id, status, created_at, expires_at, revoked_at"


def _timestamp(value: datetime) -> str:
    return value.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _now() -> datetime:
    return datetime.now(UTC)


def _translate(exc: sqlite3.Error) -> StorageError | Conflict | IntegrityViolation:
    code = getattr(exc, "sqlite_errorcode", None)
    if code in (sqlite3.SQLITE_CONSTRAINT_PRIMARYKEY, sqlite3.SQLITE_CONSTRAINT_UNIQUE):
        return Conflict("A Source Registry identity or binding already exists")
    if isinstance(exc, sqlite3.IntegrityError):
        return IntegrityViolation("Source Registry integrity constraint failed")
    return StorageError(f"Source Registry SQLite operation failed ({getattr(exc, 'sqlite_errorname', 'SQLite error')})")


def _source(row: dict) -> DataSource:
    return DataSource(source_config=json.loads(row.pop("source_config_json")), **row)


class SourceRepository:
    """A repository bound to one caller-owned SQLite transaction and thread."""

    def __init__(self, connection: sqlite3.Connection) -> None:
        if not connection.in_transaction or not connection.execute("PRAGMA foreign_keys").fetchone()[0]:
            raise StorageError("Source Repository requires a transaction with foreign keys enabled")
        self._connection = connection

    @classmethod
    @contextmanager
    def transaction(cls, database: SQLiteDatabase, *, write: bool = False) -> Iterator["SourceRepository"]:
        """Own a short unit of work. Pass the resulting repository to all participating operations."""
        try:
            with database.connect(immediate=write) as connection:
                yield cls(connection)
        except sqlite3.Error as exc:
            raise _translate(exc) from None
        except OSError:
            raise StorageError("Could not open the Source Registry SQLite file") from None

    def _query(self, sql: str, parameters: tuple) -> list[dict]:
        try:
            with closing(self._connection.cursor()) as cursor:
                cursor.row_factory = sqlite3.Row
                return [dict(row) for row in cursor.execute(sql, parameters)]
        except sqlite3.Error as exc:
            raise _translate(exc) from None

    def _one(self, sql: str, parameters: tuple) -> dict:
        rows = self._query(sql, parameters)
        if not rows:
            raise NotFound("Source Registry record not found")
        return rows[0]

    def _insert(self, table: str, values: dict) -> None:
        # Table and column names come only from repository-owned models/constants.
        columns = ", ".join(values)
        placeholders = ", ".join("?" for _ in values)
        parameters = tuple(
            str(value) if isinstance(value, UUID) else _timestamp(value) if isinstance(value, datetime) else value
            for value in values.values()
        )
        self._query(f"INSERT INTO {table} ({columns}) VALUES ({placeholders})", parameters)

    def _get(self, table: str, column: str, identifier: Identifier, fields: str = "*") -> dict:
        return self._one(f"SELECT {fields} FROM {table} WHERE {column} = ?", (str(_ID.validate_python(identifier)),))

    def _disable(self, table: str, column: str, identifier: Identifier) -> None:
        self._one(
            f"""UPDATE {table}
                SET updated_at = CASE WHEN status = 'ACTIVE' THEN ? ELSE updated_at END, status = 'DISABLED'
                WHERE {column} = ? RETURNING {column}""",
            (_timestamp(_now()), str(_ID.validate_python(identifier))),
        )

    def create_environment(
        self, *, name: str, description: str | None = None, environment_id: Identifier | None = None
    ) -> Environment:
        now = _now()
        entry = Environment(environment_id=uuid4() if environment_id is None else environment_id,
                            name=name, description=description, created_at=now, updated_at=now)
        self._insert("environments", entry.model_dump())
        return entry

    def get_environment(self, environment_id: Identifier) -> Environment:
        return Environment.model_validate(self._get("environments", "environment_id", environment_id))

    def list_environments(self) -> list[Environment]:
        return [Environment.model_validate(row) for row in self._query(
            "SELECT * FROM environments ORDER BY environment_id", (),
        )]

    def disable_environment(self, environment_id: Identifier) -> Environment:
        self._disable("environments", "environment_id", environment_id)
        return self.get_environment(environment_id)

    def create_client(
        self, *, environment_id: Identifier, name: str, client_type: str, client_id: Identifier | None = None
    ) -> IngestionClient:
        now = _now()
        entry = IngestionClient(client_id=uuid4() if client_id is None else client_id, environment_id=environment_id,
                                name=name, client_type=client_type, created_at=now, updated_at=now)
        self._insert("ingestion_clients", entry.model_dump())
        return entry

    def get_client(self, client_id: Identifier) -> IngestionClient:
        return IngestionClient.model_validate(self._get("ingestion_clients", "client_id", client_id))

    def list_clients(self, environment_id: Identifier) -> list[IngestionClient]:
        return [IngestionClient.model_validate(row) for row in self._query(
            "SELECT * FROM ingestion_clients WHERE environment_id = ? ORDER BY client_id",
            (str(_ID.validate_python(environment_id)),),
        )]

    def disable_client(self, client_id: Identifier) -> IngestionClient:
        self._disable("ingestion_clients", "client_id", client_id)
        return self.get_client(client_id)

    def create_source(
        self, *, environment_id: Identifier, metadata: SourceMetadata, source_id: Identifier | None = None
    ) -> DataSource:
        now = _now()
        entry = DataSource(source_id=uuid4() if source_id is None else source_id, environment_id=environment_id,
                           **metadata.model_dump(), created_at=now, updated_at=now)
        values = entry.model_dump(exclude={"source_config"})
        values["source_config_json"] = json.dumps(entry.source_config, ensure_ascii=False, allow_nan=False)
        self._insert("data_sources", values)
        return entry

    def get_source(self, source_id: Identifier) -> DataSource:
        return _source(self._get("data_sources", "source_id", source_id))

    def list_sources(self, environment_id: Identifier) -> list[DataSource]:
        return [_source(row) for row in self._query(
            "SELECT * FROM data_sources WHERE environment_id = ? ORDER BY source_id",
            (str(_ID.validate_python(environment_id)),),
        )]

    def update_source_metadata(self, source_id: Identifier, metadata: SourceMetadata) -> DataSource:
        """Replace the editable metadata fields. Identity, environment and status are kept."""
        # Revalidate mutable JSON contents in case the caller edited them after model validation.
        metadata = SourceMetadata.model_validate(metadata.model_dump())
        return _source(self._one(
            """UPDATE data_sources SET name = ?, source_type_hint = ?, producer_hint = ?,
               source_config_json = ?, updated_at = ? WHERE source_id = ? RETURNING *""",
            (metadata.name, metadata.source_type_hint, metadata.producer_hint,
             json.dumps(metadata.source_config, ensure_ascii=False, allow_nan=False),
             _timestamp(_now()), str(_ID.validate_python(source_id))),
        ))

    def rename_source(self, source_id: Identifier, name: str) -> DataSource:
        return _source(self._one(
            "UPDATE data_sources SET name = ?, updated_at = ? WHERE source_id = ? RETURNING *",
            (_TEXT.validate_python(name), _timestamp(_now()), str(_ID.validate_python(source_id))),
        ))

    def disable_source(self, source_id: Identifier) -> DataSource:
        self._disable("data_sources", "source_id", source_id)
        return self.get_source(source_id)

    def create_binding(
        self, *, environment_id: Identifier, client_id: Identifier, source_id: Identifier,
        external_source_id: str, binding_id: Identifier | None = None
    ) -> SourceBinding:
        now = _now()
        entry = SourceBinding(binding_id=uuid4() if binding_id is None else binding_id,
                              environment_id=environment_id, client_id=client_id, source_id=source_id,
                              external_source_id=external_source_id, created_at=now, updated_at=now)
        self._insert("source_bindings", entry.model_dump())
        return entry

    def get_binding(self, binding_id: Identifier) -> SourceBinding:
        return SourceBinding.model_validate(self._get("source_bindings", "binding_id", binding_id))

    def list_source_bindings(self, source_id: Identifier) -> list[SourceBinding]:
        return [SourceBinding.model_validate(row) for row in self._query(
            "SELECT * FROM source_bindings WHERE source_id = ? ORDER BY binding_id",
            (str(_ID.validate_python(source_id)),),
        )]

    def disable_binding(self, binding_id: Identifier) -> SourceBinding:
        self._disable("source_bindings", "binding_id", binding_id)
        return self.get_binding(binding_id)

    def resolve_binding(self, client_id: Identifier, external_source_id: str) -> ResolvedBinding:
        row = self._one(
            """SELECT b.binding_id, b.environment_id, b.client_id, b.source_id, b.external_source_id,
               b.status AS binding_status, e.status AS environment_status, c.status AS client_status,
               s.status AS source_status, s.name, s.source_type_hint, s.producer_hint, s.source_config_json
               FROM source_bindings b JOIN environments e ON e.environment_id = b.environment_id
               JOIN ingestion_clients c ON c.client_id = b.client_id AND c.environment_id = b.environment_id
               JOIN data_sources s ON s.source_id = b.source_id AND s.environment_id = b.environment_id
               WHERE b.client_id = ? AND b.external_source_id = ?""",
            (str(_ID.validate_python(client_id)), _TEXT.validate_python(external_source_id)),
        )
        metadata = SourceMetadata(name=row.pop("name"), source_type_hint=row.pop("source_type_hint"),
                                  producer_hint=row.pop("producer_hint"), source_config=json.loads(row.pop("source_config_json")))
        return ResolvedBinding(source_metadata=metadata, **row)

    def store_credential_digest(
        self, *, client_id: Identifier, secret_digest: str, expires_at: datetime | None = None,
        credential_id: Identifier | None = None
    ) -> ClientCredential:
        if not isinstance(secret_digest, str) or not secret_digest.strip():
            raise ValueError("An already-computed credential digest is required")
        credential = ClientCredential(credential_id=uuid4() if credential_id is None else credential_id,
                                      client_id=client_id, created_at=_now(), expires_at=expires_at)
        self._insert("client_credentials", {**credential.model_dump(), "secret_digest": secret_digest})
        return credential

    def get_credential(self, credential_id: Identifier) -> ClientCredential:
        return ClientCredential.model_validate(
            self._get("client_credentials", "credential_id", credential_id, _CREDENTIAL_COLUMNS)
        )

    def get_credential_digest(self, credential_id: Identifier) -> SecretStr:
        """Internal use only. Ordinary reads never select or expose the digest."""
        return SecretStr(self._get("client_credentials", "credential_id", credential_id, "secret_digest")["secret_digest"])

    def revoke_credential(self, credential_id: Identifier) -> ClientCredential:
        row = self._one(
            f"""UPDATE client_credentials SET revoked_at = CASE WHEN status = 'ACTIVE' THEN ? ELSE revoked_at END,
                status = 'REVOKED' WHERE credential_id = ? RETURNING {_CREDENTIAL_COLUMNS}""",
            (_timestamp(_now()), str(_ID.validate_python(credential_id))),
        )
        return ClientCredential.model_validate(row)
