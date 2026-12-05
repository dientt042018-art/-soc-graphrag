import json
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from pydantic import (
    UUID4,
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)

from .errors import Conflict, NotFound
from .models import NonBlank, SourceMetadata
from .repository import SourceRepository


class _Spec(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)


class EnvironmentSpec(_Spec):
    environment_id: UUID4
    name: NonBlank
    description: str | None = None


class ClientSpec(_Spec):
    client_id: UUID4
    environment_id: UUID4
    name: NonBlank
    client_type: NonBlank


class SourceSpec(_Spec):
    source_id: UUID4
    environment_id: UUID4
    name: NonBlank
    source_type_hint: NonBlank | None = None
    producer_hint: NonBlank | None = None
    source_config: dict[str, None] = Field(default_factory=dict, max_length=0)

    def metadata(self) -> SourceMetadata:
        return SourceMetadata(**self.model_dump(exclude={"source_id", "environment_id"}))


class BindingSpec(_Spec):
    binding_id: UUID4
    environment_id: UUID4
    client_id: UUID4
    source_id: UUID4
    external_source_id: NonBlank


class ProvisioningConfig(_Spec):
    schema_version: Literal[1]
    environment: EnvironmentSpec
    client: ClientSpec
    sources: tuple[SourceSpec, ...]
    bindings: tuple[BindingSpec, ...]

    @field_validator("schema_version", mode="before")
    @classmethod
    def integer_version(cls, value):
        if type(value) is not int:
            raise ValueError("Schema version must be a JSON integer")
        return value

    @model_validator(mode="after")
    def verify_scope(self):
        environment = self.environment.environment_id
        if any(item.environment_id != environment for item in (self.client, *self.sources, *self.bindings)):
            raise ValueError("All objects must belong to the declared environment")
        source_ids = {source.source_id for source in self.sources}
        if len(source_ids) != len(self.sources) or len({b.binding_id for b in self.bindings}) != len(self.bindings):
            raise ValueError("Duplicate source or binding ID")
        if len({b.external_source_id for b in self.bindings}) != len(self.bindings):
            raise ValueError("Duplicate external source ID for client")
        if any(b.client_id != self.client.client_id or b.source_id not in source_ids for b in self.bindings):
            raise ValueError("Bindings must reference the declared client and a declared source")
        return self


@dataclass(frozen=True)
class ProvisioningResult:
    created: int
    unchanged: int


def load_config(path: Path) -> ProvisioningConfig:
    def unique_object(pairs):
        result = dict(pairs)
        if len(result) != len(pairs):
            raise ValueError("Provisioning JSON contains a duplicate object key")
        return result

    return ProvisioningConfig.model_validate(json.loads(path.read_bytes(), object_pairs_hook=unique_object))


def provision_sources(
    repository: SourceRepository, config: ProvisioningConfig, *, dry_run: bool = False
) -> ProvisioningResult:
    """Reconcile inside the caller's transaction. Any conflict must abort that transaction."""
    created = unchanged = 0

    def reconcile(kind: str, identity, read: Callable, expected: dict, create: Callable) -> None:
        nonlocal created, unchanged
        try:
            current = read(identity)
        except NotFound:
            if not dry_run:
                create()
            created += 1
        else:
            if current.model_dump(include=expected.keys()) != expected:
                raise Conflict(f"{kind} {identity} differs from the provisioning configuration")
            unchanged += 1

    environment = config.environment
    values = environment.model_dump()
    reconcile("Environment", environment.environment_id, repository.get_environment, values,
              lambda: repository.create_environment(**values))
    client = config.client
    values = client.model_dump()
    reconcile("Client", client.client_id, repository.get_client, values, lambda: repository.create_client(**values))
    for source in config.sources:
        reconcile("Source", source.source_id, repository.get_source, source.model_dump(),
                  lambda: repository.create_source(environment_id=source.environment_id,
                                                   source_id=source.source_id, metadata=source.metadata()))
    for binding in config.bindings:
        # The binding's natural key may already be owned by a different configured ID.
        try:
            current = repository.resolve_binding(binding.client_id, binding.external_source_id)
        except NotFound:
            pass
        else:
            if current.binding_id != binding.binding_id:
                raise Conflict(f"Binding {binding.binding_id} conflicts with an existing external source assignment")
        values = binding.model_dump()
        reconcile("Binding", binding.binding_id, repository.get_binding, values,
                  lambda: repository.create_binding(**values))
    return ProvisioningResult(created, unchanged)
