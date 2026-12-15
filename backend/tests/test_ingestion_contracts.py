import base64
import hashlib
import json
from datetime import UTC, datetime, timedelta, timezone
from uuid import UUID

import pytest

from soc_graphrag.modules.acquisition import limits
from soc_graphrag.modules.acquisition.contracts import (
    ErrorCode,
    ExternalMessage,
    IngestionError,
    build_envelope,
    build_partition_key,
    deserialize_envelope,
    parse_external_json,
    serialize_envelope,
    validate_external_message,
    validate_payload,
)
from soc_graphrag.modules.source_registry.service_models import AuthorizedSourceContext

ENVIRONMENT_ID = UUID("de12ab00-9fd4-44eb-9011-000000000001")
CLIENT_ID = UUID("de12ab00-9fd4-44eb-9011-000000000002")
SOURCE_ID = UUID("de12ab00-9fd4-44eb-9011-000000000003")
BINDING_ID = UUID("de12ab00-9fd4-44eb-9011-000000000004")
CREDENTIAL_ID = UUID("de12ab00-9fd4-44eb-9011-000000000005")
OTHER_ID = UUID("de12ab00-9fd4-44eb-9011-000000000006")
EXTERNAL_SOURCE_ID = " Synthetic.Source "
AUTHORIZED_AT = datetime(2026, 12, 5, 2, 3, 4, 567890, UTC)
RECEIVED_AT = AUTHORIZED_AT - timedelta(microseconds=3)
SYNTHETIC_KEY = f"soc_v1.{CREDENTIAL_ID}.{'x' * 43}"
SYNTHETIC_DIGEST = hashlib.sha256(b"synthetic metadata test").hexdigest()


def _request(raw=b"synthetic\x00\n", **overrides):
    fields = {
        "contract_version": "1.0",
        "message_id": " Message-1 ",
        "external_source_id": EXTERNAL_SOURCE_ID,
        "log_type_hint": "test",
        "content_type": "application/octet-stream",
        "payload_encoding": "base64",
        "payload": base64.b64encode(raw).decode("ascii"),
    }
    fields.update(overrides)
    return fields


@pytest.fixture
def context():
    return AuthorizedSourceContext(
        environment_id=ENVIRONMENT_ID,
        client_id=CLIENT_ID,
        source_id=SOURCE_ID,
        binding_id=BINDING_ID,
        credential_id=CREDENTIAL_ID,
        external_source_id=EXTERNAL_SOURCE_ID,
        producer_hint="Synthetic producer",
        source_type_hint="Synthetic source",
        source_config_json='{"nested":{"names":["thử nghiệm"]},"count":1}',
        authorized_at=AUTHORIZED_AT,
    )


def _envelope(context, **overrides):
    return build_envelope(validate_external_message(_request(**overrides)), context, received_at=RECEIVED_AT)


def test_ac01_valid_external_message_preserves_exact_text():
    request = _request()
    request.pop("log_type_hint")
    message = parse_external_json(json.dumps(request).encode("utf-8"))
    assert message.message_id == " Message-1 "
    assert message.external_source_id == EXTERNAL_SOURCE_ID
    assert message.log_type_hint is None


def test_time_context_round_trips_without_rewriting_payload(context):
    raw = b"Jan  7 13:02:09 fixture sshd[1]: Accepted password\n"
    calendar = {"year": 2022, "utc_offset": "+00:00", "source_ref": "gather/fixture/facts.json"}
    message = parse_external_json(json.dumps(_request(raw, time_context=calendar)).encode())
    envelope = build_envelope(message, context, received_at=RECEIVED_AT)
    stored = deserialize_envelope(serialize_envelope(envelope))
    assert stored.time_context.model_dump() == calendar
    assert stored.validated_payload.raw == raw
    assert stored.payload_sha256 == hashlib.sha256(raw).hexdigest()
    legacy = serialize_envelope(_envelope(context))
    assert "time_context" not in json.loads(legacy)
    assert deserialize_envelope(legacy).time_context is None


@pytest.mark.parametrize("calendar", [
    {"year": True, "utc_offset": "+00:00"},
    {"year": "2022", "utc_offset": "+00:00"},
    {"year": 2022, "utc_offset": "+24:00"},
    {"year": 2022, "utc_offset": "+00:60"},
    {"year": 2022, "utc_offset": "+00:00", "time": 0},
])
def test_invalid_time_context_rejected(calendar):
    with pytest.raises(IngestionError, match="^invalid_contract$"):
        validate_external_message(_request(time_context=calendar))


def test_ac02_rejects_unsupported_version(context):
    with pytest.raises(IngestionError, match="^unsupported_version$"):
        validate_external_message(_request(contract_version="2.0"))

    wire = json.loads(serialize_envelope(_envelope(context)))
    wire["envelope_version"] = "2.0"
    with pytest.raises(IngestionError, match="^unsupported_version$"):
        deserialize_envelope(json.dumps(wire).encode())


@pytest.mark.parametrize("field", [
    "contract_version", "message_id", "external_source_id", "content_type", "payload_encoding", "payload",
])
def test_ac03_rejects_missing_required_field(field):
    request = _request()
    request.pop(field)
    with pytest.raises(IngestionError, match="^invalid_contract$"):
        validate_external_message(request)


@pytest.mark.parametrize("field", [
    "environment_id", "client_id", "source_id", "binding_id", "credential_id", "dataset_id", "scenario_id",
    "replay_session_id",
])
def test_ac04_rejects_extra_fields(field):
    with pytest.raises(IngestionError, match="^invalid_contract$"):
        validate_external_message(_request(**{field: "synthetic"}))


@pytest.mark.parametrize(("field", "value"), [
    ("contract_version", 1.0), ("message_id", 42), ("external_source_id", True), ("log_type_hint", {}),
    ("content_type", ["text/plain"]), ("payload_encoding", "BASE64"), ("payload", b"Zg=="), ("payload", 123),
])
def test_ac05_does_not_coerce_field_types(field, value):
    with pytest.raises(IngestionError, match="^invalid_contract$"):
        validate_external_message(_request(**{field: value}))


def test_ac06_rejects_batch_json():
    with pytest.raises(IngestionError, match="^invalid_contract$"):
        parse_external_json(json.dumps([_request()]).encode())


@pytest.mark.parametrize("encoded", ["_w==", "Zg", "Zg===", "Zg==\n", "Z g==", "Zh==", " Zg==", "é==="])
def test_ac07_rejects_noncanonical_base64(encoded):
    with pytest.raises(IngestionError, match="^invalid_base64$"):
        validate_external_message(_request(payload=encoded))


def test_ac08_rejects_empty_payload():
    with pytest.raises(IngestionError, match="^empty_payload$"):
        validate_external_message(_request(raw=b""))


@pytest.mark.parametrize(("raw", "content_type"), [
    pytest.param('{"message":"thử nghiệm"}\n'.encode(), "application/json", id="AC-09-utf8-json"),
    pytest.param(b"message\r\nsecond line\n", "text/plain", id="AC-10-text"),
    pytest.param(b"\xff\xfd\x00\n\x01", "application/octet-stream", id="AC-11-binary"),
])
def test_payload_round_trip(raw, content_type, context):
    envelope = _envelope(context, raw=raw, content_type=content_type)
    restored = deserialize_envelope(serialize_envelope(envelope))
    assert restored.validated_payload.raw == raw


def test_ac12_hash_and_size_use_raw_bytes(context):
    raw = bytes(range(256))
    envelope = _envelope(context, raw=raw)
    assert envelope.payload_size_bytes == len(raw)
    assert envelope.payload_sha256 == hashlib.sha256(raw).hexdigest()


def test_ac13_payload_limit_before_and_after_decode(monkeypatch):
    limit = limits.MAX_RAW_PAYLOAD_BYTES
    accepted = base64.b64encode(b"a" * limit).decode()
    same_encoded_length = base64.b64encode(b"a" * (limit + 1)).decode()
    assert len(accepted) == len(same_encoded_length) == limits.MAX_BASE64_CHARS
    assert validate_payload(accepted).size_bytes == limit
    with pytest.raises(IngestionError, match="^payload_too_large$"):
        validate_payload(same_encoded_length)

    def unexpected_decode(*args, **kwargs):
        pytest.fail("Oversized encoded payload reached the decoder")

    monkeypatch.setattr(base64, "b64decode", unexpected_decode)
    with pytest.raises(IngestionError, match="^payload_too_large$"):
        validate_payload("A" * (limits.MAX_BASE64_CHARS + 1))


def test_ac14_internal_ids_and_timestamps_come_from_soc(context):
    envelope = _envelope(context)
    for field in ("environment_id", "client_id", "source_id", "binding_id", "credential_id",
                  "producer_hint", "source_type_hint", "authorized_at"):
        assert getattr(envelope, field) == getattr(context, field)
    assert envelope.received_at == RECEIVED_AT
    assert envelope.envelope_version == "1.0"


def test_ac15_source_context_match_is_case_and_whitespace_sensitive(context):
    for source in (EXTERNAL_SOURCE_ID.lower(), EXTERNAL_SOURCE_ID.strip()):
        with pytest.raises(IngestionError, match="^source_context_mismatch$"):
            _envelope(context, external_source_id=source)


def test_ac16_source_config_snapshot_is_detached(context):
    first = _envelope(context)
    second = _envelope(context)
    original = context.source_config
    first.source_config["nested"]["names"].append("envelope only")
    original["nested"]["names"].append("context copy only")
    assert second.source_config == context.source_config == {"nested": {"names": ["thử nghiệm"]}, "count": 1}


def test_ac17_envelope_wire_format_round_trip(context):
    envelope = _envelope(context)
    wire = serialize_envelope(envelope)
    body = json.loads(wire)
    assert set(body) == {
        "envelope_version", "contract_version", "message_id", "environment_id", "client_id", "source_id",
        "binding_id", "credential_id", "external_source_id", "log_type_hint", "producer_hint", "source_type_hint",
        "source_config", "received_at", "authorized_at", "content_type", "payload_encoding", "payload",
        "payload_size_bytes", "payload_sha256",
    }
    assert body["environment_id"] == str(ENVIRONMENT_ID)
    assert body["authorized_at"] == "2026-12-05T02:03:04.567890Z"
    assert body["payload"] == _request()["payload"]
    assert "thử nghiệm".encode() in wire
    assert wire == json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode()
    assert deserialize_envelope(wire) == envelope


def test_ac18_rejects_oversized_envelope(context, monkeypatch):
    with pytest.raises(IngestionError, match="^envelope_too_large$"):
        deserialize_envelope(b" " * (limits.MAX_ENVELOPE_BYTES + 1))

    envelope = _envelope(context)
    wire_size = len(serialize_envelope(envelope))
    monkeypatch.setattr(limits, "MAX_ENVELOPE_BYTES", wire_size)
    assert len(serialize_envelope(envelope)) == wire_size
    monkeypatch.setattr(limits, "MAX_ENVELOPE_BYTES", wire_size - 1)
    with pytest.raises(IngestionError, match="^envelope_too_large$"):
        serialize_envelope(envelope)


def test_ac19_partition_key_is_canonical_and_stable(context):
    first = _envelope(context)
    second = _envelope(context.model_copy(update={"credential_id": OTHER_ID}), message_id="different")
    assert build_partition_key(first.environment_id, first.source_id) == (
        build_partition_key(second.environment_id, second.source_id)
    ) == b"de12ab00-9fd4-44eb-9011-000000000001:de12ab00-9fd4-44eb-9011-000000000003"


def test_ac20_partition_key_changes_if_environment_or_source_changes():
    assert len({
        build_partition_key(ENVIRONMENT_ID, SOURCE_ID),
        build_partition_key(OTHER_ID, SOURCE_ID),
        build_partition_key(ENVIRONMENT_ID, OTHER_ID),
    }) == 3


def test_ac21_payload_and_credentials_are_not_disclosed(context):
    synthetic_raw = b"synthetic sensitive raw bytes"
    message = validate_external_message(_request(raw=synthetic_raw))
    envelope = build_envelope(message, context, received_at=RECEIVED_AT)
    encoded = message.payload
    for model in (message, envelope, message.validated_payload, envelope.validated_payload):
        assert encoded not in repr(model)
        assert synthetic_raw.decode() not in repr(model)
    assert json.loads(serialize_envelope(envelope)).pop("payload") == encoded

    request = _request(raw=synthetic_raw, **{SYNTHETIC_KEY: SYNTHETIC_DIGEST})
    for validate in (validate_external_message, ExternalMessage.model_validate):
        with pytest.raises(IngestionError, match="^invalid_contract$") as caught:
            validate(request)
        for representation in (str(caught.value), repr(caught.value)):
            assert all(value not in representation for value in (SYNTHETIC_KEY, SYNTHETIC_DIGEST, encoded))

    for config in ({"nested": [{"secret_digest": SYNTHETIC_DIGEST}]}, {"nested": [SYNTHETIC_KEY]},
                   {"API-key": "synthetic"}, {"authentication_proof": "synthetic"}):
        changed = context.model_copy(update={"source_config_json": json.dumps(config)})
        with pytest.raises(IngestionError, match="^invalid_contract$"):
            build_envelope(message, changed, received_at=RECEIVED_AT)
    assert SYNTHETIC_KEY.encode() not in serialize_envelope(envelope)
    assert SYNTHETIC_DIGEST.encode() not in serialize_envelope(envelope)


def test_ac22_content_type_and_hint_do_not_parse_log_data(context):
    raw = b"{this is not JSON\x00\xff"
    envelope = _envelope(context, raw=raw, content_type="application/json", log_type_hint="json")
    assert deserialize_envelope(serialize_envelope(envelope)).validated_payload.raw == raw
    assert {"event_time", "raw_record_id", "processing_unit_id", "normalized_event_id"}.isdisjoint(
        envelope.model_dump()
    )


@pytest.mark.parametrize(("field", "limit"), [
    ("message_id", limits.MAX_MESSAGE_ID_CHARS), ("external_source_id", limits.MAX_EXTERNAL_SOURCE_ID_CHARS),
    ("log_type_hint", limits.MAX_LOG_TYPE_HINT_CHARS), ("content_type", limits.MAX_CONTENT_TYPE_CHARS),
])
def test_text_limits_and_control_characters(field, limit):
    boundary = "ắ" * limit
    assert getattr(validate_external_message(_request(**{field: boundary})), field) == boundary
    for invalid in (boundary + "x", "x\u0085y", "x\x00y", "x\ud800y"):
        with pytest.raises(IngestionError, match="^invalid_contract$"):
            validate_external_message(_request(**{field: invalid}))


@pytest.mark.parametrize("field", ["message_id", "external_source_id", "content_type"])
def test_required_text_cannot_be_blank(field):
    with pytest.raises(IngestionError, match="^invalid_contract$"):
        validate_external_message(_request(**{field: " "}))


def test_external_body_limit_on_buffered_json():
    wire = json.dumps(_request()).encode().ljust(limits.MAX_HTTP_BODY_BYTES)
    assert parse_external_json(wire).message_id == " Message-1 "
    with pytest.raises(IngestionError, match="^body_too_large$"):
        parse_external_json(wire + b" ")


@pytest.mark.parametrize("bad_json", [b'"key":1,"key":2', b'"key":Infinity', b'"key":NaN', b'"key":1e999'])
def test_duplicate_keys_and_non_finite_numbers_rejected(context, bad_json):
    with pytest.raises(IngestionError, match="^invalid_contract$"):
        parse_external_json(b"{" + bad_json + b"}")
    wire = serialize_envelope(_envelope(context)).replace(b'"count":1', bad_json)
    with pytest.raises(IngestionError, match="^serialization_failure$"):
        deserialize_envelope(wire)


def test_non_finite_numbers_rejected_on_serialization(context):
    envelope = _envelope(context)
    envelope.source_config["invalid"] = float("nan")
    with pytest.raises(IngestionError, match="^serialization_failure$"):
        serialize_envelope(envelope)


def test_serializer_revalidates_modified_envelope(context):
    envelope = _envelope(context).model_copy(update={"payload_size_bytes": 1})
    with pytest.raises(IngestionError, match="^payload_integrity_mismatch$"):
        serialize_envelope(envelope)


def test_source_config_size_counts_utf8_bytes(context):
    key_overhead = len(b'{"text":""}')
    count = (limits.MAX_SOURCE_CONFIG_BYTES - key_overhead) // 2
    text = "é" * count + "x" * ((limits.MAX_SOURCE_CONFIG_BYTES - key_overhead) % 2)
    exact = context.model_copy(update={"source_config_json": json.dumps({"text": text})})
    excessive = context.model_copy(update={"source_config_json": json.dumps({"text": text + "x"})})
    assert _envelope(exact).source_config == {"text": text}
    with pytest.raises(IngestionError, match="^source_config_too_large$"):
        _envelope(excessive)


@pytest.mark.parametrize(("field", "value"), [
    ("payload_size_bytes", 1), ("payload_sha256", "0" * 64), ("payload", "Zg=="),
])
def test_deserialization_rejects_payload_integrity_mismatch(context, field, value):
    body = json.loads(serialize_envelope(_envelope(context)))
    body[field] = value
    with pytest.raises(IngestionError) as caught:
        deserialize_envelope(json.dumps(body).encode())
    assert caught.value.code is ErrorCode.PAYLOAD_INTEGRITY_MISMATCH


@pytest.mark.parametrize("tz", [None, timezone(timedelta(hours=1))])
def test_timestamps_require_utc(context, tz):
    with pytest.raises(IngestionError, match="^invalid_contract$"):
        build_envelope(validate_external_message(_request()), context, received_at=RECEIVED_AT.replace(tzinfo=tz))
    changed = context.model_copy(update={"authorized_at": AUTHORIZED_AT.replace(tzinfo=tz)})
    with pytest.raises(IngestionError, match="^invalid_contract$"):
        _envelope(changed)
