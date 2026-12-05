import json
from datetime import datetime
from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    PrivateAttr,
    SecretStr,
    computed_field,
)

from .models import ClientCredential


class _ServiceModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)


class IssuedCredential(_ServiceModel):
    credential: ClientCredential
    api_key: SecretStr = Field(repr=False)


class AuthenticatedClient(_ServiceModel):
    environment_id: UUID
    client_id: UUID
    credential_id: UUID
    _proof: bytes | None = PrivateAttr(default=None)


class AuthorizedSourceContext(_ServiceModel):
    environment_id: UUID
    client_id: UUID
    source_id: UUID
    binding_id: UUID
    credential_id: UUID
    external_source_id: str
    producer_hint: str | None
    source_type_hint: str | None
    authorized_at: datetime
    source_config_json: str = Field(exclude=True, repr=False)

    @computed_field(repr=False)
    @property
    def source_config(self) -> dict[str, JsonValue]:
        """Each access returns a detached copy of the configuration snapshot."""
        return json.loads(self.source_config_json)
