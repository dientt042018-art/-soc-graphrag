"""Verify source profiles and adaptation with disposable SQLite and a read-only sample."""

import argparse
import base64
import binascii
import hashlib
import json
import tempfile
from collections import Counter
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
from soc_graphrag.modules.normalization.source_adapter import (
    AdaptErrorCode,
    AdaptStage,
    AdaptStatus,
    SourceAdapterService,
)
from soc_graphrag.modules.normalization.source_adapter.models import (
    ProfileSelectionStatus,
)
from soc_graphrag.modules.normalization.source_adapter.profile_loader import (
    load_profile,
)
from soc_graphrag.modules.normalization.source_adapter.registry import ProfileRegistry
from soc_graphrag.modules.normalization.source_adapter.selector import ProfileSelector
from soc_graphrag.modules.raw_ingestion.models import (
    KafkaStreamIdentity,
    PersistenceStatus,
)
from soc_graphrag.modules.raw_ingestion.repository import RawRepository
from soc_graphrag.modules.source_registry.models import SourceMetadata
from soc_graphrag.modules.source_registry.provisioning import (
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
            )
        )
    check(
        Counter(row.source for row in fixtures)
        == {source: spec[1] for source, spec in PROFILES.items()},
        "Sample source counts differ from the expected 135-record pack",
    )
    return fixtures, digest


def open_temporary_archive(
    path: Path, extra_hints: dict[str, str] | None = None
) -> tuple[RawRepository, dict[str, AuthorizedSourceContext]]:
    check(not path.exists(), "Verifier requires a new temporary database")
    config = load_config(ROOT / "resources/source_registry/development.json")
    database = SQLiteDatabase(path)
    with database.connect(immediate=True) as connection:
        check(
            apply_migrations(connection) == (1, 2), "Expected migrations 0001 and 0002"
        )
        repository = SourceRepository(connection)
        check(
            provision_sources(repository, config).created == 8,
            "Development fixture provisioning failed",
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
) -> list[UUID]:
    ids = []
    for offset, fixture in enumerate(fixtures):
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


@dataclass(slots=True)
class SourceCounts:
    archived: int = 0
    decoded: int = 0
    selected: int = 0
    adapted: int = 0
    decode_errors: Counter[str] = field(default_factory=Counter)
    selection_errors: Counter[str] = field(default_factory=Counter)
    adaptation_errors: Counter[str] = field(default_factory=Counter)

    def summary(self) -> dict:
        return {
            "archived": self.archived,
            "DECODED": self.decoded,
            "SELECTED": self.selected,
            "ADAPTED": self.adapted,
            "decode_errors": dict(self.decode_errors),
            "selection_errors": dict(self.selection_errors),
            "adaptation_errors": dict(self.adaptation_errors),
        }


def verify_sample(path: Path, temporary: Path) -> dict:
    fixtures, digest = read_sample(path)
    registry = ProfileRegistry.from_directory(PROFILE_DIRECTORY)
    selector = ProfileSelector(registry)
    service = SourceAdapterService(registry)
    decoder = PayloadDecoder()
    repository, contexts = open_temporary_archive(temporary / "source-sample.sqlite3")
    ids = archive(repository, fixtures, contexts)
    before = read_snapshot(repository, ids)
    counts = {source: SourceCounts() for source in PROFILES}

    for offset, (fixture, raw_id, snapshot) in enumerate(
        zip(fixtures, ids, before, strict=True)
    ):
        raw, state, receipts = snapshot
        check_record(
            raw, state, receipts, raw_id, fixture, contexts[fixture.source], offset
        )
        count = counts[fixture.source]
        count.archived += 1
        decoded = decoder.decode(raw)
        selection = selector.select(decoded)
        outcome = service.adapt(decoded)
        check(decoded.raw_record is raw, f"Fixture {offset} lost Decoder provenance")
        if decoded.status is DecodeStatus.DECODED:
            count.decoded += 1
        else:
            count.decode_errors[decoded.error_code.value] += 1
        if selection.status is ProfileSelectionStatus.SELECTED:
            count.selected += 1
        else:
            count.selection_errors[selection.reason_code.value] += 1
        if outcome.status is AdaptStatus.REJECTED:
            check(
                outcome.adapted_record is None,
                f"Fixture {offset} returned a partial record",
            )
            if outcome.stage is AdaptStage.ADAPTATION:
                count.adaptation_errors[outcome.error_code.value] += 1
            else:
                check(
                    outcome.error_code is selection.reason_code,
                    f"Fixture {offset} lost selection error",
                )
            continue

        count.adapted += 1
        adapted = outcome.adapted_record
        profile_id = PROFILES[fixture.source][0]
        expected = registry.get(profile_id)
        check(
            adapted.decoded is decoded
            and adapted.raw_record is raw
            and adapted.raw_record_id == raw_id,
            f"Fixture {offset} lost adapter provenance",
        )
        check(
            adapted.profile_reference is expected.reference
            and adapted.profile_reference is selection.profile_reference
            and adapted.selection_evidence == selection.evidence
            and adapted.profile_reference.version == "1.1.0"
            and adapted.payload_pointer == ""
            and adapted.payload_kind is decoded.payload.kind
            and adapted.producer_candidate == expected.profile.producer_candidate
            and adapted.parser_route == expected.profile.parser
            and adapted.payload == decoded.payload.value,
            f"Fixture {offset} selected an unexpected projection or profile",
        )
    check(
        read_snapshot(repository, ids) == before,
        "Normalization changed raw records, receipts, or processing state",
    )
    return {
        "sample_sha256": digest,
        "sources": {
            source: count.summary() for source, count in sorted(counts.items())
        },
        "unchanged_pending": len(ids),
    }


def verify_extensibility(temporary: Path) -> dict[str, str]:
    source_id = "fixture-wrapper"
    other_id = "fixture-unmatched"
    repository, contexts = open_temporary_archive(
        temporary / "source-extension.sqlite3",
        {source_id: "fixture-json", other_id: "fixture-unmatched"},
    )
    primary = {
        "schema_version": 1,
        "profile_id": "fixture.wrapper",
        "version": "1.0.0",
        "selector": {
            "producer_hint": "fixture-json",
            "source_type_hint": "fixture-container",
            "payload_kind": "JSON_OBJECT",
        },
        "detection": {"equals": {"/format": "fixture-v1"}},
        "adaptation": {
            "payload_pointer": "/wrapper/payload",
            "output_kind": "JSON_OBJECT",
        },
        "producer_candidate": "fixture-json",
        "parser": {"family": "structured"},
    }
    fixture_dir = temporary / "extension-profiles"
    fixture_dir.mkdir()
    path = fixture_dir / "wrapper.json"
    profile_wire = json.dumps(primary).encode("utf-8")
    path.write_bytes(profile_wire)
    loaded = load_profile(path)
    production = ProfileRegistry.from_directory(PROFILE_DIRECTORY)
    registry = ProfileRegistry((*production.profiles, loaded))
    service = SourceAdapterService(registry)
    path.write_text(
        json.dumps({**primary, "profile_id": "fixture.ambiguous"}), encoding="utf-8"
    )
    ambiguous = SourceAdapterService(
        ProfileRegistry((*registry.profiles, load_profile(path)))
    )

    document = {
        "format": "fixture-v1",
        "wrapper": {"payload": {"array": [1, 2]}, "metadata": "keep"},
    }
    valid = json.dumps(document).encode("utf-8")
    fixtures = [
        FixtureRecord(source_id, "application/json", None, valid),
        FixtureRecord(other_id, "application/json", None, valid),
        FixtureRecord(source_id, "text/plain", None, b"fixture text\r\n"),
        FixtureRecord(source_id, "application/json", None, b'{"format":"different"}'),
        FixtureRecord(
            source_id, "application/json", None, b'{"format":"fixture-v1","wrapper":{}}'
        ),
    ]
    ids = archive(repository, fixtures, contexts)
    before = read_snapshot(repository, ids)
    decoder = PayloadDecoder()
    decoded = []
    for offset, (fixture, raw_id, snapshot) in enumerate(
        zip(fixtures, ids, before, strict=True)
    ):
        raw, state, receipts = snapshot
        check_record(
            raw, state, receipts, raw_id, fixture, contexts[fixture.source], offset
        )
        result = decoder.decode(raw)
        check(
            result.status is DecodeStatus.DECODED,
            f"Extension fixture {offset} failed to decode",
        )
        decoded.append(result)

    checks = (
        (
            "before_profile",
            SourceAdapterService(production).adapt(decoded[0]),
            AdaptStage.SELECTION,
            ProfileSelectionStatus.PROFILE_NOT_FOUND,
        ),
        (
            "unexpected_source_hint",
            service.adapt(decoded[1]),
            AdaptStage.SELECTION,
            ProfileSelectionStatus.PROFILE_NOT_FOUND,
        ),
        (
            "wrong_payload_kind",
            service.adapt(decoded[2]),
            AdaptStage.SELECTION,
            ProfileSelectionStatus.PAYLOAD_KIND_MISMATCH,
        ),
        (
            "detection_mismatch",
            service.adapt(decoded[3]),
            AdaptStage.SELECTION,
            ProfileSelectionStatus.STRUCTURE_MISMATCH,
        ),
        (
            "profile_ambiguity",
            ambiguous.adapt(decoded[0]),
            AdaptStage.SELECTION,
            ProfileSelectionStatus.PROFILE_AMBIGUOUS,
        ),
        (
            "missing_payload_pointer",
            service.adapt(decoded[4]),
            AdaptStage.ADAPTATION,
            AdaptErrorCode.PAYLOAD_PATH_NOT_FOUND,
        ),
    )
    summaries = {}
    for name, outcome, stage, code in checks:
        check(
            outcome.status is AdaptStatus.REJECTED
            and outcome.stage is stage
            and outcome.error_code is code
            and outcome.adapted_record is None,
            f"Extension case {name} returned an unexpected result",
        )
        summaries[name] = f"{stage.value}/{code.value}"

    success = service.adapt(decoded[0])
    adapted = success.adapted_record
    check(
        success.status is AdaptStatus.ADAPTED
        and adapted.raw_record is before[0][0]
        and adapted.decoded is decoded[0]
        and adapted.profile_reference is loaded.reference
        and adapted.profile_reference.sha256 == hashlib.sha256(profile_wire).hexdigest()
        and adapted.payload_pointer == "/wrapper/payload"
        and adapted.payload == {"array": [1, 2]},
        "Extension did not select the nested payload from the registry snapshot",
    )
    adapted.payload["array"].append(3)
    check(
        decoded[0].payload.value == document,
        "Editing the adapted object changed the decoded wrapper",
    )
    check(
        read_snapshot(repository, ids) == before,
        "Extension changed raw records, receipts, or processing state",
    )
    return {
        **summaries,
        "new_profile": success.status.value,
        "wrapper_and_raw": "UNCHANGED",
        "processing": "5 PENDING unchanged",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--sample",
        type=Path,
        required=True,
        help="Read-only 135-record JSONL sample",
    )
    args = parser.parse_args()
    try:
        with tempfile.TemporaryDirectory(prefix="soc-source-adapter-") as directory:
            temporary = Path(directory)
            sample = verify_sample(args.sample, temporary)
            extension = verify_extensibility(temporary)
        print(
            json.dumps(
                {"sample": sample, "extension": extension}, indent=2, sort_keys=True
            )
        )
        return int(
            any(
                counts["ADAPTED"] != counts["archived"]
                for counts in sample["sources"].values()
            )
        )
    except (
        OSError,
        AssertionError,
        json.JSONDecodeError,
        UnicodeDecodeError,
        binascii.Error,
    ) as error:
        parser.exit(1, f"Verification failed ({type(error).__name__})\n")


if __name__ == "__main__":
    raise SystemExit(main())
