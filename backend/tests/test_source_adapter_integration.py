import base64
import hashlib
import json
import runpy
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

import pytest
from test_payload_decoder import raw_record

from soc_graphrag.modules.acquisition.contracts import TimeContext
from soc_graphrag.modules.normalization.decoder.service import PayloadDecoder
from soc_graphrag.modules.normalization.mapping import MappingRegistry
from soc_graphrag.modules.normalization.mapping_input import BuildContext
from soc_graphrag.modules.normalization.parsers import (
    ParserConfigRegistry,
    ParserRegistry,
    ParserService,
)
from soc_graphrag.modules.normalization.parsers.models import (
    ParseErrorCode,
    ParseStatus,
)
from soc_graphrag.modules.normalization.pipeline import NormalizationPipeline
from soc_graphrag.modules.normalization.source_adapter import (
    AdaptStatus,
    SourceAdapterService,
)
from soc_graphrag.modules.normalization.source_adapter.registry import ProfileRegistry

ROOT = Path(__file__).resolve().parents[2]
VERIFIER = runpy.run_path(str(ROOT / "scripts/verify-source-adapter.py"))
PROFILES = ROOT / "resources/source_profiles"
DEVELOPMENT = Path(r"D:\SOC-Datasets\russellmitchell_development")


def test_collector_is_the_only_shipped_adaptation_and_preserves_metadata():
    registry = ProfileRegistry.from_directory(PROFILES)
    (entry,) = registry.profiles
    assert (
        entry.reference.sha256
        == hashlib.sha256(
            (PROFILES / "openssh_collector.json").read_bytes()
        ).hexdigest()
    )
    msg = "Jan 7 13:02:09 host sshd[1]: Accepted password for fixture from 192.0.2.5 port 1010 ssh2"
    raw = raw_record(json.dumps({"message": msg}, separators=(",", ":")).encode())
    raw = raw.model_copy(
        update={
            "source": raw.source.model_copy(update={"producer_hint": "openssh"}),
            "log_type_hint": "ssh_login_accepted",
            "time_context": TimeContext(
                year=2022, utc_offset="+00:00", source_ref="test-clock"
            ),
        }
    )
    decoded = PayloadDecoder().decode(raw)
    result = SourceAdapterService(registry).adapt(decoded)
    assert result.status is AdaptStatus.ADAPTED
    assert result.adapted_record.payload == msg
    parser = ParserService(
        ParserRegistry.defaults(),
        ParserConfigRegistry.from_directory(ROOT / "resources/parser_configs"),
    )
    parsed = parser.parse(result.adapted_record).parsed_record
    assert parsed.raw_record is raw and parsed.raw_record.source is raw.source
    assert parsed.raw_record.time_context is raw.time_context
    assert parsed.raw_record.raw_payload == raw.raw_payload
    assert parsed.raw_record.log_type_hint == "ssh_login_accepted"
    assert parsed.provenance.payload_pointer == "/message"
    assert parsed.mapping_source_type == "syslog_text"
    assert parsed.original_event_type == "ssh_login_accepted"
    assert parsed.adaptation_reference is entry.reference
    assert parsed.parser_config_reference.config_id == "openssh.auth.accepted"


def test_direct_russellmitchell_records_bypass_with_original_raw_receipts(
    tmp_path, russell_sample
):
    result = VERIFIER["verify_sample"](russell_sample, tmp_path)
    assert (
        result["sample_sha256"]
        == "2830ab19389ea8c4bc483f91aaafb1c974c6271376ef819e743a7713ec5b10cd"
    )
    assert result["unchanged_pending"] == 135
    assert result["sources"] == {
        source: {"archived": count, "DECODED": count, "BYPASSED": count}
        for source, count in {
            "suricata-01": 100,
            "linux-auth-01": 29,
            "ansible-01": 6,
        }.items()
    }


def test_bypass_keeps_raw_receipt_and_pending_state_in_temporary_sqlite(tmp_path):
    fixture = VERIFIER["FixtureRecord"](
        "linux-auth-01",
        "text/plain",
        "ssh_login_accepted",
        b"Jan 7 13:02:09 host sshd[1]: Accepted password for fixture from 192.0.2.5 port 1010 ssh2\n",
        {"year": 2022, "utc_offset": "+00:00", "source_ref": "fixture-clock"},
    )
    result = VERIFIER["verify_records"]([fixture], tmp_path)
    assert result["unchanged_pending"] == 1
    assert result["sources"]["linux-auth-01"] == {
        "archived": 1,
        "DECODED": 1,
        "BYPASSED": 1,
    }


@pytest.mark.skipif(
    not (DEVELOPMENT / "manifest.json").is_file(),
    reason="DS.02 Development dataset unavailable",
)
def test_development_bypasses_adaptation_and_keeps_supported_candidates():
    manifest = json.loads((DEVELOPMENT / "manifest.json").read_bytes())
    time_metadata = {}
    pack = Path(
        r"D:\soc-log-replay-simulator\resources\datasets\russellmitchell-sample\records.jsonl"
    )
    assert pack.is_file(), "FIX.04 pack with digest-bound SSH time context is required"
    with pack.open("rb") as rows:
        for line in rows:
            item = json.loads(line)
            if item.get("time_context"):
                digest = hashlib.sha256(
                    base64.b64decode(item["payload"], validate=True)
                ).hexdigest()
                assert digest == item["provenance"]["raw_sha256"]
                time_metadata[digest] = TimeContext.model_validate(item["time_context"])

    service = NormalizationPipeline(
        MappingRegistry.from_directory(allow_draft=True), None
    )
    context = BuildContext(
        processing_run_id="fix05b", processing_unit_id="candidate-probe"
    )
    expected_routes = {
        "suricata/flow": ("flow", "structured", "suricata.eve.flow", "eve_json"),
        "suricata/alert": ("alert", "structured", "suricata.eve.alert", "eve_json"),
        "suricata/dns": ("dns", "structured", "suricata.eve.dns", "eve_json"),
        "openssh/login_success": (
            "ssh_login_accepted",
            "text",
            "openssh.auth.accepted",
            "syslog_text",
        ),
        "linux_audit/user_auth": (
            "user_auth",
            "key_value",
            "linux.audit.pam",
            "audit_text",
        ),
        "linux_audit/user_acct": (
            "user_acct",
            "key_value",
            "linux.audit.pam",
            "audit_text",
        ),
        "linux_audit/user_start": (
            "user_start",
            "key_value",
            "linux.audit.pam",
            "audit_text",
        ),
        "apache_access/http_request": (
            "http_request",
            "text",
            "apache.access.request",
            "apache_access_text",
        ),
    }
    wrong_hints = {
        "suricata/alert": "flow",
        "suricata/dns": "flow",
        "linux_audit/user_auth": "user_start",
        "linux_audit/user_acct": "user_auth",
        "linux_audit/user_start": "user_acct",
    }
    totals = Counter()
    unmapped = Counter()
    rejected_mismatches = Counter()
    candidates = Counter()
    with (DEVELOPMENT / "provenance.jsonl").open("rb") as rows:
        for line in rows:
            row = json.loads(line)
            source, kind = row["source"], row["event_type"]
            group = f"{source}/{kind}"
            with (DEVELOPMENT / row["file"]).open("rb") as raw_file:
                raw_file.seek(row["offset"])
                payload = raw_file.read(row["bytes"])
            assert len(payload) == row["bytes"]
            assert hashlib.sha256(payload).hexdigest() == row["sha256"]
            media = "application/json" if source == "suricata" else "text/plain"
            raw = raw_record(payload, media)
            time = time_metadata[row["sha256"]] if source == "openssh" else None
            raw = raw.model_copy(
                update={
                    "source": raw.source.model_copy(update={"producer_hint": source}),
                    "log_type_hint": "ssh_login_accepted"
                    if source == "openssh"
                    else kind,
                    "time_context": time,
                }
            )
            decoded = service._decoder.decode(raw)
            adapted = service._adapter.adapt(decoded)
            assert adapted.status is AdaptStatus.BYPASSED and adapted.decoded is decoded
            assert adapted.decoded.raw_record is raw
            assert adapted.decoded.raw_record.time_context is time
            totals[group] += 1
            parsed = service._parser.parse(adapted)
            assert parsed.status is ParseStatus.PARSED, (
                group,
                row["record_id"],
                parsed.error_code,
            )
            assert parsed.parsed_record.raw_record is raw
            assert parsed.parsed_record.adaptation_reference is None
            assert (
                parsed.parsed_record.original_event_type,
                parsed.parsed_record.parser_reference.family,
                parsed.parsed_record.parser_config_reference.config_id,
                parsed.parsed_record.mapping_source_type,
            ) == expected_routes[group]
            if source == "suricata":
                assert parsed.parsed_record.data == decoded.payload.value
            if group in wrong_hints:
                mismatch = raw.model_copy(update={"log_type_hint": wrong_hints[group]})
                wrong = service._parser.parse(
                    service._adapter.adapt(service._decoder.decode(mismatch))
                )
                assert wrong.status is ParseStatus.REJECTED
                assert (
                    wrong.error_code is ParseErrorCode.UNSUPPORTED_RECORD_TYPE
                    and wrong.parsed_record is None
                )
                rejected_mismatches[group] += 1
            built = service._input_builder.build(parsed, context)
            assert built.trace.adaptation_reference is None
            (ref,) = built.mapping_input.provenance.raw_refs
            assert ref["raw_record_id"] == str(raw.raw_record_id)
            assert ref["sha256"] == row["sha256"] and ref["adaptation_pointer"] == ""
            assert (
                built.trace.parser_config_reference
                is parsed.parsed_record.parser_config_reference
            )
            if time is not None:
                assert built.source_evidence.time.context.year == time.year
                assert built.source_evidence.time.context.utc_offset == time.utc_offset
            mapped = service._mapping.map(built)
            if group not in {"suricata/flow", "openssh/login_success"}:
                assert (
                    mapped.classification.status == "NO_MATCH"
                    and mapped.execution is None
                )
                unmapped[group] += 1
                continue
            assert (
                mapped.classification.status == "CLASSIFIED"
                and mapped.execution.committable
            )
            event = service._event_builder.build(mapped)
            assert event.event_build_status == "BUILT"
            if source == "suricata":
                instant = datetime.fromisoformat(decoded.payload.value["timestamp"])
            else:
                instant = datetime.strptime(
                    f"{time.year} {parsed.parsed_record.data['timestamp_text']} {time.utc_offset}",
                    "%Y %b %d %H:%M:%S %z",
                )
            elapsed = instant - datetime(1970, 1, 1, tzinfo=UTC)
            expected_time = (
                elapsed.days * 86_400_000
                + elapsed.seconds * 1_000
                + elapsed.microseconds // 1000
            )
            assert type(event.candidate_event["time"]) is int
            assert event.candidate_event["time"] == expected_time
            assert event.candidate_event["class_uid"] == (
                4001 if source == "suricata" else 3002
            )
            candidates[group] += 1
    assert totals == {
        group: values["records"]
        for group, values in manifest["counts"]["breakdown"]["group"].items()
    }
    assert sum(totals.values()) == 266
    assert candidates == {"suricata/flow": 52, "openssh/login_success": 29}
    assert sum(unmapped.values()) == 185 and len(unmapped) == 6
    assert rejected_mismatches == {group: totals[group] for group in wrong_hints}
