"""Verify source profiles and adaptation with disposable SQLite and a read-only sample."""

import argparse
import base64
import hashlib
import json
import tempfile
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from uuid import UUID

from soc_graphrag.infrastructure.kafka.consumer import KafkaRecord
from soc_graphrag.infrastructure.migrations import apply_migrations
from soc_graphrag.infrastructure.sqlite import SQLiteDatabase
from soc_graphrag.modules.acquisition.contracts import (
    build_envelope,
    build_partition_key,
    serialize_envelope,
    validate_external_message,
)
from soc_graphrag.modules.normalization.decoder.models import DecodeStatus
from soc_graphrag.modules.normalization.decoder.service import PayloadDecoder
from soc_graphrag.modules.normalization.mapping_input.attribution import (
    ApprovedSourceConfiguration,
)
from soc_graphrag.modules.normalization.source_adapter import (
    AdaptStatus,
    SourceAdapterService,
)
from soc_graphrag.modules.normalization.source_adapter.registry import ProfileRegistry
from soc_graphrag.modules.raw_ingestion.models import (
    KafkaStreamIdentity,
    PersistenceStatus,
)
from soc_graphrag.modules.raw_ingestion.repository import RawRepository
from soc_graphrag.modules.source_registry.models import SourceMetadata
from soc_graphrag.modules.source_registry.provisioning import (
    apply_producer_approval,
    load_config,
    provision_sources,
)
from soc_graphrag.modules.source_registry.repository import SourceRepository
from soc_graphrag.modules.source_registry.service import SourceRegistryService
from soc_graphrag.modules.source_registry.service_models import AuthorizedSourceContext

ROOT = Path(__file__).resolve().parents[1]
PROFILE_DIRECTORY = ROOT / "resources/source_profiles"
PROFILES = {
    "suricata-01": ("suricata.eve", 100),
    "linux-auth-01": ("openssh.auth", 29),
    "ansible-01": ("ansible.facts", 6),
}
MAX_SAMPLE_BYTES = 2 * 1024 * 1024
STREAM = KafkaStreamIdentity(
    cluster_id="fixture", topic_incarnation="source-adapter-b3"
)


@dataclass(frozen=True, slots=True)
class FixtureRecord:
    source: str
    content_type: str
    log_type_hint: str | None
    raw: bytes = field(repr=False)
    time_context: dict | None = None


def check(condition: bool, detail: str) -> None:
    if not condition:
        raise AssertionError(detail)


def read_sample(path: Path) -> tuple[list[FixtureRecord], str]:
    with path.open("rb") as sample:
        wire = sample.read(MAX_SAMPLE_BYTES + 1)
    check(len(wire) <= MAX_SAMPLE_BYTES, "Sample exceeds verifier size limit")
    digest = hashlib.sha256(wire).hexdigest()
    fixtures = []
    for index, line in enumerate(wire.decode("utf-8").splitlines(), start=1):
        item = json.loads(line)
        encoded = item["payload"]
        raw = base64.b64decode(encoded, validate=True)
        check(
            item["payload_encoding"] == "base64"
            and base64.b64encode(raw).decode() == encoded,
            f"Sample row {index} does not contain canonical Base64",
        )
        check(
            hashlib.sha256(raw).hexdigest() == item["provenance"]["raw_sha256"],
            f"Sample row {index} provenance digest mismatch",
        )
        fixtures.append(
            FixtureRecord(
                item["external_source_id"],
                item["content_type"],
                item["log_type_hint"],
                raw,
                item.get("time_context"),
            )
        )
    check(
        Counter(row.source for row in fixtures)
        == {source: spec[1] for source, spec in PROFILES.items()},
        "Sample source counts differ from the expected 135-record pack",
    )
    return fixtures, digest


def open_temporary_archive(
    path: Path,
    extra_hints: dict[str, str] | None = None,
    *,
    approvals: Iterable[ApprovedSourceConfiguration] = (),
) -> tuple[RawRepository, dict[str, AuthorizedSourceContext]]:
    check(not path.exists(), "Verifier requires a new temporary database")
    config = load_config(ROOT / "resources/source_registry/development.json")
    database = SQLiteDatabase(path)
    with database.connect(immediate=True) as connection:
        check(
            apply_migrations(connection) == (1, 2, 3, 4, 5, 6, 7, 8, 9),
            "Expected migrations 0001Ã¢â‚¬â€œ0008",
        )
        repository = SourceRepository(connection)
        check(
            provision_sources(repository, config).created == 8,
            "Development fixture provisioning failed",
        )
        for approval in approvals:
            check(
                apply_producer_approval(repository, approval),
                "Fixture approval was not applied",
            )
        for external_id, producer_hint in (extra_hints or {}).items():
            environment_id = config.environment.environment_id
            source = repository.create_source(
                environment_id=environment_id,
                metadata=SourceMetadata(
                    name=external_id,
                    producer_hint=producer_hint,
                    source_type_hint="fixture-container",
                ),
            )
            repository.create_binding(
                environment_id=environment_id,
                client_id=config.client.client_id,
                source_id=source.source_id,
                external_source_id=external_id,
            )
    service = SourceRegistryService(database)
    credential = service.issue_credential(config.client.client_id)
    ids = [binding.external_source_id for binding in config.bindings] + list(
        extra_hints or {}
    )
    contexts = {
        external_id: service.authorize_ingestion(credential.api_key, external_id)
        for external_id in ids
    }
    return RawRepository(database), contexts


def archive(
    repository: RawRepository,
    fixtures: list[FixtureRecord],
    contexts: dict[str, AuthorizedSourceContext],
    *,
    start_offset: int = 0,
) -> list[UUID]:
    ids = []
    for offset, fixture in enumerate(fixtures, start_offset):
        context = contexts[fixture.source]
        message = validate_external_message(
            {
                "contract_version": "1.0",
                "message_id": f"source-adapter-verification-{offset}",
                "external_source_id": fixture.source,
                "log_type_hint": fixture.log_type_hint,
                "content_type": fixture.content_type,
                "payload_encoding": "base64",
                "payload": base64.b64encode(fixture.raw).decode("ascii"),
                "time_context": fixture.time_context,
            }
        )
        envelope = build_envelope(message, context, received_at=context.authorized_at)
        record = KafkaRecord(
            "fixture.source-adapter",
            0,
            offset,
            build_partition_key(context.environment_id, context.source_id),
            serialize_envelope(envelope),
            None,
        )
        persisted = repository.persist_validated(STREAM, record, envelope)
        raw_id = persisted.receipt.raw_record_id
        check(
            persisted.status is PersistenceStatus.ARCHIVED
            and persisted.durable
            and raw_id is not None,
            f"Fixture {offset} did not archive",
        )
        ids.append(raw_id)
    check(len(set(ids)) == len(fixtures), "Archived identities are not unique")
    return ids


def read_snapshot(repository, ids):
    with repository.read() as reader:
        return [
            (
                reader.get_raw_record(raw_id),
                reader.get_processing_state(raw_id),
                reader.list_receipts(raw_id),
            )
            for raw_id in ids
        ]


def check_record(raw, state, receipts, raw_id, fixture, context, offset):
    check(
        raw is not None and raw.raw_record_id == raw_id,
        f"Fixture {offset} raw identity mismatch",
    )
    check(
        raw.raw_payload == fixture.raw
        and (
            raw.time_context.model_dump(exclude_none=True) if raw.time_context else None
        )
        == fixture.time_context
        and raw.payload_size_bytes == len(fixture.raw)
        and raw.payload_sha256 == hashlib.sha256(fixture.raw).hexdigest(),
        f"Fixture {offset} raw bytes or digest mismatch",
    )
    check(
        (raw.content_type, raw.log_type_hint, raw.message_id)
        == (
            fixture.content_type,
            fixture.log_type_hint,
            f"source-adapter-verification-{offset}",
        ),
        f"Fixture {offset} acquisition metadata mismatch",
    )
    check(
        raw.source.model_dump()
        == {
            **context.model_dump(),
            "received_at": context.authorized_at,
        },
        f"Fixture {offset} archived source snapshot mismatch",
    )
    check(
        state is not None and state.status == "PENDING",
        f"Fixture {offset} is not PENDING",
    )
    check(
        len(receipts) == 1
        and receipts[0].raw_record_id == raw_id
        and receipts[0].coordinates.stream == STREAM
        and receipts[0].coordinates.offset == offset,
        f"Fixture {offset} receipt mismatch",
    )


def verify_sample(path: Path, temporary: Path) -> dict:
    fixtures, digest = read_sample(path)
    return {"sample_sha256": digest, **verify_records(fixtures, temporary)}


def verify_records(fixtures: list[FixtureRecord], temporary: Path) -> dict:
    repository, contexts = open_temporary_archive(temporary / "sample.sqlite3")
    ids = archive(repository, fixtures, contexts)
    before = read_snapshot(repository, ids)
    adapter = SourceAdapterService(ProfileRegistry.from_directory(PROFILE_DIRECTORY))
    decoder = PayloadDecoder()
    counts = {source: Counter() for source in PROFILES}
    for index, (fixture, raw_id, snapshot) in enumerate(
        zip(fixtures, ids, before, strict=True)
    ):
        raw, state, receipts = snapshot
        check_record(
            raw, state, receipts, raw_id, fixture, contexts[fixture.source], index
        )
        decoded = decoder.decode(raw)
        outcome = adapter.adapt(decoded)
        check(decoded.status is DecodeStatus.DECODED, "Expected decoded payload")
        check(
            outcome.status is AdaptStatus.BYPASSED and outcome.decoded is decoded,
            "Direct sources must preserve the decoded object",
        )
        counts[fixture.source].update({"archived": 1, "DECODED": 1, "BYPASSED": 1})
    check(read_snapshot(repository, ids) == before, "Adaptation changed the archive")
    return {
        "unchanged_pending": len(ids),
        "sources": {source: dict(count) for source, count in counts.items()},
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sample", required=True, type=Path)
    args = parser.parse_args()
    try:
        with tempfile.TemporaryDirectory(prefix="soc-source-adapter-") as directory:
            report = verify_sample(args.sample, Path(directory))
        print(json.dumps({"sample": report}, indent=2))
    except (OSError, AssertionError, ValueError) as error:
        parser.exit(1, f"Verification failed ({type(error).__name__})\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
