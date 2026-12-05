import json
from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal

from pydantic import (
    UUID4,
    AfterValidator,
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    StringConstraints,
    field_validator,
)

NonBlank = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
RegistryStatus = Literal["ACTIVE", "DISABLED"]


def _utc_milliseconds(value: datetime) -> datetime:
    if value.utcoffset() != timedelta(0):
        raise ValueError("Timestamp must be UTC")
    return value.astimezone(UTC).replace(microsecond=value.microsecond // 1000 * 1000)


UtcTimestamp = Annotated[AwareDatetime, AfterValidator(_utc_milliseconds)]


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)


class _RegistryRecord(_Model):
    status: RegistryStatus = "ACTIVE"
    created_at: UtcTimestamp
    updated_at: UtcTimestamp


class Environment(_RegistryRecord):
    environment_id: UUID4
    name: NonBlank
    description: str | None = None


class IngestionClient(_RegistryRecord):
    client_id: UUID4
    environment_id: UUID4
    name: NonBlank
    client_type: NonBlank


class SourceMetadata(_Model):
    name: NonBlank
    source_type_hint: str | None = None
    producer_hint: str | None = None
    source_config: dict[str, JsonValue] = Field(default_factory=dict)

    @field_validator("source_config")
    @classmethod
    def validate_json(cls, value: dict[str, JsonValue]) -> dict[str, JsonValue]:
        json.dumps(value, allow_nan=False)
        return value


class DataSource(_RegistryRecord, SourceMetadata):
    source_id: UUID4
    environment_id: UUID4


class SourceBinding(_RegistryRecord):
    binding_id: UUID4
    environment_id: UUID4
    client_id: UUID4
    source_id: UUID4
    external_source_id: NonBlank


class ResolvedBinding(_Model):
    binding_id: UUID4
    environment_id: UUID4
    client_id: UUID4
    source_id: UUID4
    external_source_id: NonBlank
    source_metadata: SourceMetadata
    environment_status: RegistryStatus
    client_status: RegistryStatus
    source_status: RegistryStatus
    binding_status: RegistryStatus


class ClientCredential(_Model):
    credential_id: UUID4
    client_id: UUID4
    status: Literal["ACTIVE", "REVOKED"] = "ACTIVE"
    created_at: UtcTimestamp
    expires_at: UtcTimestamp | None = None
    revoked_at: UtcTimestamp | None = None
