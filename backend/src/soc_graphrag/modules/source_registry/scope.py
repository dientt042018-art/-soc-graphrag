"""Explicit, replay-only DS.02 scope assertions. Not real-world identity resolution."""

import hashlib
import json
import re
from collections import defaultdict
from pathlib import Path
from typing import Annotated, Literal

from pydantic import (
    UUID4,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

from ..acquisition.contracts import IngestionError, validate_source_config
from .errors import Conflict
from .models import SourceMetadata
from .repository import SourceRepository

SCOPE_KEY = "soc_identity_scope"
Token = Annotated[str, StringConstraints(strict=True, pattern=r"^[A-Za-z0-9_-]{1,128}$")]
Digest = Annotated[str, StringConstraints(strict=True, pattern=r"^[0-9a-f]{64}$")]
Producer = Literal["openssh", "linux_audit", "suricata", "apache_access"]
_SSH_HEADER = re.compile(rb"^[A-Za-z]{3}\s+\d+ \d\d:\d\d:\d\d (\S+) sshd\[")


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class ScopeAssignment(_Model):
    source_id: UUID4
    binding_id: UUID4
    external_source_id: str
    producer: Producer
    host_partition: Token
    record_count: int = Field(strict=True, gt=0)
    archive_members: tuple[str, ...]
    observed_ssh_hostnames: tuple[Token, ...] = ()

    @model_validator(mode="after")
    def check_assignment(self):
        if self.external_source_id != f"ds02-{self.producer}-{self.host_partition}":
            raise ValueError("Assignment must match DS.02 external source ID")
        if not self.archive_members or tuple(sorted(set(self.archive_members))) != self.archive_members:
            raise ValueError("Archive members must be nonempty, sorted and unique")
        if bool(self.observed_ssh_hostnames) != (self.producer == "openssh"):
            raise ValueError("SSH hostname evidence must be supplied only for OpenSSH")
        return self


class ScopePlan(_Model):
    schema_version: Literal[1]
    dataset_id: Literal["russellmitchell_development"]
    environment_id: UUID4
    client_id: UUID4
    provenance_sha256: Digest
    assignments: tuple[ScopeAssignment, ...]

    @field_validator("schema_version", mode="before")
    @classmethod
    def integer_version(cls, value):
        if type(value) is not int:
            raise ValueError("Expected integer version")
        return value

    @model_validator(mode="after")
    def check_unique(self):
        for field in ("source_id", "binding_id", "external_source_id"):
            if len({getattr(a, field) for a in self.assignments}) != len(self.assignments):
                raise ValueError("Duplicate assignment")
        if not self.assignments:
            raise ValueError("Empty scope plan")
        return self


def load_scope_plan(path: Path) -> ScopePlan:
    def unique_object(pairs):
        result = dict(pairs)
        if len(result) != len(pairs):
            raise ValueError("Duplicate JSON key in scope plan")
        return result

    return ScopePlan.model_validate(json.loads(path.read_bytes(), object_pairs_hook=unique_object))


def verify_dataset(plan: ScopePlan, dataset: Path) -> None:
    """Check source partitions and raw evidence, never read labels/ground truth."""
    dataset = dataset.resolve()
    provenance = (dataset / "provenance.jsonl").read_bytes()
    if hashlib.sha256(provenance).hexdigest() != plan.provenance_sha256:
        raise ValueError("Dataset provenance digest mismatch")
    groups = defaultdict(list)
    seen = set()
    for line in provenance.splitlines():
        row = json.loads(line)
        source, host = row["source"], row["host"]
        member = row["archive_member"]
        if not member.startswith(f"gather/{host}/logs/") or row["record_id"] in seen:
            raise ValueError("Invalid or duplicate dataset provenance")
        seen.add(row["record_id"])
        if source == "suricata" and row.get("sensor") != host:
            raise ValueError("Sensor partition mismatch")
        path = (dataset / row["file"]).resolve()
        if not path.is_relative_to(dataset / "raw"):
            raise ValueError("Invalid raw file path")
        if (
            type(row["offset"]) is not int
            or row["offset"] < 0
            or type(row["bytes"]) is not int
            or row["bytes"] <= 0
        ):
            raise ValueError("Invalid raw byte range")
        with path.open("rb") as stream:
            stream.seek(row["offset"])
            raw = stream.read(row["bytes"])
        if len(raw) != row["bytes"] or hashlib.sha256(raw).hexdigest() != row["sha256"]:
            raise ValueError("Raw digest mismatch")
        hostname = None
        if source == "openssh":
            match = _SSH_HEADER.match(raw)
            if match is None:
                raise ValueError("Unrecognized direct OpenSSH header")
            hostname = match[1].decode("ascii")
        groups[source, host].append((member, hostname))
    if set(groups) != {(a.producer, a.host_partition) for a in plan.assignments}:
        raise ValueError("Scope plan does not cover the dataset source partitions exactly")
    for assignment in plan.assignments:
        records = groups[assignment.producer, assignment.host_partition]
        if (
            len(records) != assignment.record_count
            or tuple(sorted({member for member, _ in records})) != assignment.archive_members
            or tuple(sorted({h for _, h in records if h is not None})) != assignment.observed_ssh_hostnames
        ):
            raise ValueError("Scope evidence mismatch")


def scope_metadata(plan: ScopePlan, assignment: ScopeAssignment) -> dict:
    """Logical dataset scopes only. Host name comparisons are not account identity."""
    prefix = f"ds02:{plan.environment_id}:{plan.provenance_sha256}"
    host = assignment.host_partition
    result = {
        "schema_version": 1,
        "scope_kind": "development_replay",
        "dataset_id": plan.dataset_id,
        "provenance_sha256": plan.provenance_sha256,
        "environment_id": str(plan.environment_id),
        "source_id": str(assignment.source_id),
        "client_id": str(plan.client_id),
        "binding_id": str(assignment.binding_id),
        "external_source_id": assignment.external_source_id,
        "producer": assignment.producer,
        "dataset_host_partition": host,
        "evidence": {
            "record_count": assignment.record_count,
            "archive_members": list(assignment.archive_members),
            "observed_ssh_hostnames": list(assignment.observed_ssh_hostnames),
        },
    }
    if assignment.producer == "suricata":
        result["sensor_scope"] = f"{prefix}:sensor:{host}"
    if assignment.producer in ("openssh", "linux_audit", "apache_access"):
        result["host_scope"] = f"{prefix}:host:{host}"
    if assignment.producer in ("openssh", "linux_audit"):
        result["account_observation_scope"] = f"{prefix}:host-account-label:{host}"
    return result


def apply_scopes(repository: SourceRepository, plan: ScopePlan, *, dry_run: bool = True) -> int:
    """Validate all assignments before writes. Caller owns transaction and dataset check."""
    client = repository.get_client(plan.client_id)
    if client.environment_id != plan.environment_id or client.client_type != "log-replay-simulator":
        raise Conflict("Scope plan requires the declared replay client")
    pending = []
    for assignment in plan.assignments:
        binding = repository.resolve_binding(plan.client_id, assignment.external_source_id)
        if (binding.environment_id, binding.source_id, binding.binding_id) != (
            plan.environment_id, assignment.source_id, assignment.binding_id
        ) or any(
            status != "ACTIVE"
            for status in (
                binding.environment_status, binding.client_status,
                binding.source_status, binding.binding_status,
            )
        ):
            raise Conflict("Scope assignment does not match an active registered binding")
        source = repository.get_source(assignment.source_id)
        if source.producer_hint != assignment.producer:
            raise Conflict("Source producer mismatch")
        config = dict(source.source_config)
        expected = scope_metadata(plan, assignment)
        if SCOPE_KEY in config:
            if config[SCOPE_KEY] != expected:
                raise Conflict("Existing scope differs; explicit review required")
            continue
        config[SCOPE_KEY] = expected
        try:
            validate_source_config(config)
        except IngestionError as exc:
            raise ValueError(f"Scope configuration violates ingestion contract: {exc.code.value}") from None
        pending.append((
            source.source_id,
            SourceMetadata(
                name=source.name,
                producer_hint=source.producer_hint,
                source_type_hint=source.source_type_hint,
                source_config=config,
            ),
        ))
    if not dry_run:
        for identity, metadata in pending:
            repository.update_source_metadata(identity, metadata)
    return len(pending)
