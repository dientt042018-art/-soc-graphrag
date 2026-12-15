import hashlib
from datetime import UTC, datetime
from uuid import uuid4

import pytest
from test_raw_persistence import migrate, persist, provision

from soc_graphrag.infrastructure.sqlite import SQLiteDatabase
from soc_graphrag.modules.acquisition.limits import (
    MAX_CONTENT_TYPE_CHARS,
    MAX_RAW_PAYLOAD_BYTES,
)
from soc_graphrag.modules.normalization.decoder.handlers import json_decoder
from soc_graphrag.modules.normalization.decoder.handlers.json_decoder import JsonDecoder
from soc_graphrag.modules.normalization.decoder.handlers.text_decoder import TextDecoder
from soc_graphrag.modules.normalization.decoder.models import (
    DecodedPayload,
    DecodeErrorCode,
    DecodeResult,
    DecodeStatus,
    DecodeWarning,
    PayloadKind,
)
from soc_graphrag.modules.normalization.decoder.registry import (
    DecoderRegistry,
    create_default_registry,
)
from soc_graphrag.modules.normalization.decoder.service import PayloadDecoder
from soc_graphrag.modules.raw_ingestion.models import RawRecord, SourceSnapshot
from soc_graphrag.modules.raw_ingestion.repository import RawRepository

NOW = datetime(2026, 12, 7, tzinfo=UTC)


def raw_record(payload: bytes, content_type: str = "application/json") -> RawRecord:
    return RawRecord(
        raw_record_id=uuid4(),
        message_id="fixture-message",
        contract_version="1.0",
        content_type=content_type,
        log_type_hint=None,
        payload_encoding="base64",
        raw_payload=payload,
        payload_size_bytes=len(payload),
        payload_sha256=hashlib.sha256(payload).hexdigest(),
        source=SourceSnapshot(
            environment_id=uuid4(),
            client_id=uuid4(),
            source_id=uuid4(),
            binding_id=uuid4(),
            credential_id=uuid4(),
            external_source_id="fixture-source",
            producer_hint="fixture-producer",
            source_type_hint="fixture-type",
            source_config={"fixture": ["immutable-during-decode"]},
            received_at=NOW,
            authorized_at=NOW,
        ),
        archived_at=NOW,
    )


def assert_failure(record, status, code):
    result = PayloadDecoder().decode(record)
    assert result.status is status
    assert result.error_code is code
    assert result.payload is None
    assert result.warnings == ()
    assert result.raw_record is record
    assert result.raw_record_id == record.raw_record_id


@pytest.mark.parametrize(
    "media",
    [
        "application/json",
        "Application/JSON; Charset=UTF-8",
        ' APPLICATION/JSON ; CHARSET = "uTf-8" ',
    ],
)
def test_decodes_json_object_and_preserves_source(media):
    record = raw_record(
        '{"tag":"Tiếng Việt","nested":{"items":[1,2.5,true,null,{"count":-3}]}}'.encode(),
        media,
    )
    before = record.model_dump()
    decoder = PayloadDecoder()
    result = decoder.decode(record)
    assert result.status is DecodeStatus.DECODED
    assert result.error_code is None and result.warnings == ()
    assert result.payload.kind is PayloadKind.JSON_OBJECT
    assert result.payload.value == {
        "tag": "Tiếng Việt",
        "nested": {"items": [1, 2.5, True, None, {"count": -3}]},
    }
    assert result.raw_record is record
    assert result.raw_record.source is record.source
    assert result.raw_record_id == record.raw_record_id
    assert result == decoder.decode(record)
    assert record.model_dump() == before
    assert "Tiếng Việt" not in repr(result)


@pytest.mark.parametrize("media", ["text/plain", 'Text/PLAIN; CHARSET="UTF-8"'])
def test_preserves_text_line_endings_unicode_whitespace_and_bom(media):
    text = "\ufeff  first\r\nTiếng Việt 🌱\n  \t"
    result = PayloadDecoder().decode(raw_record(text.encode(), media))
    assert result.status is DecodeStatus.DECODED
    assert result.payload.kind is PayloadKind.TEXT
    assert result.payload.value == text
    assert result.warnings == ()


def test_json_bom_warning_does_not_change_raw_record():
    data = b'\xef\xbb\xbf{"hello":"world"}\r\n'
    record = raw_record(data)
    result = PayloadDecoder().decode(record)
    assert result.status is DecodeStatus.DECODED
    assert result.payload.value == {"hello": "world"}
    assert result.warnings == (DecodeWarning.UTF8_BOM_REMOVED,)
    assert result.raw_record.raw_payload == data


@pytest.mark.parametrize(
    "declared_change", [{"payload_size_bytes": 1}, {"payload_sha256": "0" * 64}]
)
def test_rejects_length_or_sha_mismatch_before_content(declared_change):
    record = raw_record(b"broken UTF-8 \xff", "invalid").model_copy(
        update=declared_change
    )
    assert_failure(
        record, DecodeStatus.INTEGRITY_ERROR, DecodeErrorCode.PAYLOAD_INTEGRITY_MISMATCH
    )


def test_raw_size_limits():
    max_record = raw_record(b"a" * MAX_RAW_PAYLOAD_BYTES, "text/plain")
    assert PayloadDecoder().decode(max_record).status is DecodeStatus.DECODED

    oversized = max_record.model_copy(
        update={"raw_payload": max_record.raw_payload + b"a"}
    )
    assert_failure(oversized, DecodeStatus.REJECTED, DecodeErrorCode.PAYLOAD_TOO_LARGE)

    empty = max_record.model_copy(update={"raw_payload": b""})
    assert_failure(empty, DecodeStatus.REJECTED, DecodeErrorCode.EMPTY_PAYLOAD)


@pytest.mark.parametrize(
    ("media", "status", "code"),
    [
        ("text/html", DecodeStatus.UNSUPPORTED, DecodeErrorCode.UNSUPPORTED_MEDIA_TYPE),
        (
            "application/gzip",
            DecodeStatus.UNSUPPORTED,
            DecodeErrorCode.UNSUPPORTED_MEDIA_TYPE,
        ),
        (
            "application/jsonl",
            DecodeStatus.UNSUPPORTED,
            DecodeErrorCode.UNSUPPORTED_MEDIA_TYPE,
        ),
        (
            "application/vnd.fixture+json",
            DecodeStatus.UNSUPPORTED,
            DecodeErrorCode.UNSUPPORTED_MEDIA_TYPE,
        ),
        (
            "application/json; charset=utf-16",
            DecodeStatus.UNSUPPORTED,
            DecodeErrorCode.UNSUPPORTED_CHARSET,
        ),
        (
            'text/plain; charset="ISO-8859-1"',
            DecodeStatus.UNSUPPORTED,
            DecodeErrorCode.UNSUPPORTED_CHARSET,
        ),
        (
            "text/plain;charset=utf8",
            DecodeStatus.UNSUPPORTED,
            DecodeErrorCode.UNSUPPORTED_CHARSET,
        ),
        (
            "application/json; version=1",
            DecodeStatus.REJECTED,
            DecodeErrorCode.INVALID_CONTENT_TYPE,
        ),
        (
            "text/plain; charset=utf-8; charset=latin1",
            DecodeStatus.REJECTED,
            DecodeErrorCode.INVALID_CONTENT_TYPE,
        ),
        (
            "text/plain; charset=utf-8; CHARSET=utf-8",
            DecodeStatus.REJECTED,
            DecodeErrorCode.INVALID_CONTENT_TYPE,
        ),
        (
            'application/json; charset="utf-8',
            DecodeStatus.REJECTED,
            DecodeErrorCode.INVALID_CONTENT_TYPE,
        ),
        (
            'application/json; charset=""',
            DecodeStatus.REJECTED,
            DecodeErrorCode.INVALID_CONTENT_TYPE,
        ),
        (
            "application/json;",
            DecodeStatus.REJECTED,
            DecodeErrorCode.INVALID_CONTENT_TYPE,
        ),
        (
            "application/json, text/plain",
            DecodeStatus.REJECTED,
            DecodeErrorCode.INVALID_CONTENT_TYPE,
        ),
        (
            "application /json",
            DecodeStatus.REJECTED,
            DecodeErrorCode.INVALID_CONTENT_TYPE,
        ),
        (
            "application/json; charset=",
            DecodeStatus.REJECTED,
            DecodeErrorCode.INVALID_CONTENT_TYPE,
        ),
    ],
)
def test_content_type_policy(media, status, code):
    assert_failure(raw_record(b"{}", media), status, code)


def test_content_type_length_guard():
    record = raw_record(b"{}").model_copy(
        update={"content_type": " " * MAX_CONTENT_TYPE_CHARS + "application/json"}
    )
    assert_failure(record, DecodeStatus.REJECTED, DecodeErrorCode.INVALID_CONTENT_TYPE)


@pytest.mark.parametrize("media", ["application/json", "text/plain"])
@pytest.mark.parametrize(
    "payload", [b"\xc3(", b"\xff", b"\xed\xa0\x80", b"\xff\xfe{\x00}\x00"]
)
def test_rejects_malformed_utf8_without_replacement(media, payload):
    assert_failure(
        raw_record(payload, media),
        DecodeStatus.REJECTED,
        DecodeErrorCode.INVALID_ENCODING,
    )


@pytest.mark.parametrize(
    "payload", [b" \r\n\t", " \u2003\n".encode(), b"prefix\x00suffix"]
)
def test_rejects_invalid_text(payload):
    assert_failure(
        raw_record(payload, "text/plain"),
        DecodeStatus.REJECTED,
        DecodeErrorCode.INVALID_TEXT,
    )


@pytest.mark.parametrize(
    "payload",
    [
        b'{"x":}',
        b'{"x":1,}',
        b'{"x":"bad\\q"}',
        b'{"x":"literal\x00nul"}',
        b'{"x":1}\n{"x":2}',
        b'{"x":NaN}',
        b'{"x":Infinity}',
        b'{"x":-Infinity}',
        b'{"x":"\\ud800"}',
        b'{"\\udc00":"x"}',
        b'{"x":["\\udc00\\ud800"]}',
        b"\xef\xbb\xbf\xef\xbb\xbf{}",
        b" \r\n",
        b"\x1f\x8b",
    ],
)
def test_invalid_json_and_no_text_fallback(payload):
    code = (
        DecodeErrorCode.INVALID_ENCODING
        if payload == b"\x1f\x8b"
        else DecodeErrorCode.INVALID_JSON
    )
    assert_failure(raw_record(payload), DecodeStatus.REJECTED, code)


@pytest.mark.parametrize(
    "payload",
    [b'{"x":0,"x":1}', b'{"top":[{"x":0,"\\u0078":1}]}', b'{"nested":{"x":0,"x":1}}'],
)
def test_detects_duplicate_keys_at_each_depth(payload):
    assert_failure(
        raw_record(payload), DecodeStatus.REJECTED, DecodeErrorCode.DUPLICATE_JSON_KEY
    )


@pytest.mark.parametrize(
    "payload", [b"[]", b'[{"x":1}]', b'"value"', b"123", b"true", b"null"]
)
def test_unsupported_json_roots(payload):
    assert_failure(
        raw_record(payload),
        DecodeStatus.UNSUPPORTED,
        DecodeErrorCode.UNSUPPORTED_JSON_ROOT,
    )


def test_valid_surrogate_pair_and_structural_characters_in_string():
    record = raw_record(
        b'{"value":"\\ud83c\\udf31\\"' + (b"[{" * 70) + b'","\\\\":"ok"}'
    )
    result = PayloadDecoder().decode(record)
    assert result.status is DecodeStatus.DECODED
    assert result.payload.value == {"value": '🌱"' + "[{" * 70, "\\": "ok"}


@pytest.mark.parametrize("depth", [64, 65, 2_000])
def test_nesting_depth_counts_root_as_one(depth):
    payload = b'{"x":' + b"[" * (depth - 1) + b"0" + b"]" * (depth - 1) + b"}"
    record = raw_record(payload)
    if depth == 64:
        assert PayloadDecoder().decode(record).status is DecodeStatus.DECODED
    else:
        assert_failure(
            record, DecodeStatus.REJECTED, DecodeErrorCode.JSON_LIMIT_EXCEEDED
        )


@pytest.mark.parametrize(
    "number", [b"1e309", b"-1e309", b"9" * 4301, b"-" + b"9" * 4301]
)
def test_json_number_limits(number):
    assert_failure(
        raw_record(b'{"number":' + number + b"}"),
        DecodeStatus.REJECTED,
        DecodeErrorCode.JSON_LIMIT_EXCEEDED,
    )


def test_python_integer_limit_converts_to_data_error(monkeypatch):
    def limited_integer(_token):
        raise ValueError("native integer-conversion detail")

    monkeypatch.setattr(json_decoder, "int", limited_integer, raising=False)
    assert_failure(
        raw_record(b'{"number":1}'),
        DecodeStatus.REJECTED,
        DecodeErrorCode.JSON_LIMIT_EXCEEDED,
    )


def test_json_recursion_is_handled_but_other_errors_propagate(monkeypatch):
    def depth_error(*_args, **_kwargs):
        raise RecursionError("unsafe native detail")

    record = raw_record(b"{}")
    with monkeypatch.context() as parser:
        parser.setattr(json_decoder.json, "loads", depth_error)
        assert_failure(
            record, DecodeStatus.REJECTED, DecodeErrorCode.JSON_LIMIT_EXCEEDED
        )

    def unexpected(_token):
        raise RuntimeError("programming error")

    monkeypatch.setattr(json_decoder, "_parse_integer", unexpected)
    with pytest.raises(RuntimeError, match="^programming error$"):
        PayloadDecoder().decode(raw_record(b'{"number":1}'))


def test_results_and_logs_do_not_echo_raw_payload_or_config(caplog):
    secret_marker = "fixture-private-content"
    invalid = raw_record(f'{{"{secret_marker}":1,"{secret_marker}":2}}'.encode())
    result = PayloadDecoder().decode(invalid)
    assert result.error_code is DecodeErrorCode.DUPLICATE_JSON_KEY
    assert secret_marker not in repr(result)
    assert secret_marker not in caplog.text


@pytest.mark.parametrize(
    ("raw", "media", "kind", "value"),
    [
        (
            b'\xef\xbb\xbf{"fixture":[1,2]}\n',
            "application/json",
            PayloadKind.JSON_OBJECT,
            {"fixture": [1, 2]},
        ),
        (
            "  fixture \r\nTiếng Việt\n".encode(),
            "text/plain",
            PayloadKind.TEXT,
            "  fixture \r\nTiếng Việt\n",
        ),
    ],
)
def test_decodes_archived_record_from_temporary_sqlite(
    tmp_path, raw, media, kind, value
):
    database = SQLiteDatabase(tmp_path / "decoder.sqlite3")
    assert migrate(database) == (1, 2, 3, 4, 5, 6, 7, 8)
    _, _, context = provision(database)
    repo = RawRepository(database, clock=lambda: NOW)
    persisted = persist(repo, context, raw=raw, content_type=media)
    record_id = persisted.receipt.raw_record_id

    with repo.read() as reader:
        record = reader.get_raw_record(record_id)
        assert record is not None
        state = reader.get_processing_state(record_id)
        receipts = reader.list_receipts(record_id)
    assert state is not None and state.status == "PENDING"
    result = PayloadDecoder().decode(record)
    assert result.status is DecodeStatus.DECODED
    assert result.raw_record is record
    assert result.raw_record_id == record_id
    assert result.payload.kind is kind and result.payload.value == value
    with repo.read() as reader:
        assert reader.get_raw_record(record_id) == record
        assert reader.get_processing_state(record_id) == state
        assert reader.list_receipts(record_id) == receipts


def test_default_registry_resolves_builtin_handlers():
    registry = create_default_registry()
    assert isinstance(registry.get("Application/JSON"), JsonDecoder)
    assert isinstance(registry.get(" text/plain "), TextDecoder)


def test_registry_rejects_duplicate_normalized_media_type():
    registry = DecoderRegistry()
    original = TextDecoder()
    registry.register("text/plain", original)

    with pytest.raises(ValueError, match="already registered"):
        registry.register(" TEXT/PLAIN ", JsonDecoder())

    assert registry.get("text/plain") is original


def test_unregistered_media_type_returns_unsupported():
    record = raw_record(b'{"original":true}', "application/x-decoder-fixture")
    assert create_default_registry().get(record.content_type) is None
    assert_failure(
        record, DecodeStatus.UNSUPPORTED, DecodeErrorCode.UNSUPPORTED_MEDIA_TYPE
    )


def test_injected_registry_uses_its_own_handlers_without_default_fallback():
    registry = DecoderRegistry()
    decoder = PayloadDecoder(registry)
    record = raw_record(b"plain text", "application/json")
    no_handler = decoder.decode(record)
    assert no_handler.status is DecodeStatus.UNSUPPORTED
    assert no_handler.error_code is DecodeErrorCode.UNSUPPORTED_MEDIA_TYPE
    assert no_handler.payload is None

    registry.register("application/json", TextDecoder())
    result = decoder.decode(record)
    assert result.status is DecodeStatus.DECODED
    assert result.payload.kind is PayloadKind.TEXT
    assert result.payload.value == "plain text"
    assert_failure(record, DecodeStatus.REJECTED, DecodeErrorCode.INVALID_JSON)


def test_new_media_type_dispatches_to_fake_handler():
    class FixtureDecoder:
        def decode(self, record, text):
            calls.append((record, text))
            return DecodeResult(
                record,
                DecodeStatus.DECODED,
                payload=DecodedPayload(
                    PayloadKind.TEXT, text.removeprefix("synthetic:")
                ),
            )

    calls = []
    registry = create_default_registry()
    assert registry.get("text/x-fixture") is None
    registry.register("Text/X-Fixture", FixtureDecoder())
    record = raw_record(
        "synthetic:Tiếng Việt\r\n".encode(), 'TEXT/X-FIXTURE; charset="UTF-8"'
    )

    result = PayloadDecoder(registry).decode(record)

    assert calls == [(record, "synthetic:Tiếng Việt\r\n")]
    assert calls[0][0] is record
    assert result.raw_record is record
    assert result.raw_record_id == record.raw_record_id
    assert result.status is DecodeStatus.DECODED
    assert result.payload.kind is PayloadKind.TEXT
    assert result.payload.value == "Tiếng Việt\r\n"
    assert result.warnings == ()


@pytest.mark.parametrize(
    ("updates", "status", "code"),
    [
        (
            {"payload_size_bytes": 1},
            DecodeStatus.INTEGRITY_ERROR,
            DecodeErrorCode.PAYLOAD_INTEGRITY_MISMATCH,
        ),
        (
            {"payload_sha256": "0" * 64},
            DecodeStatus.INTEGRITY_ERROR,
            DecodeErrorCode.PAYLOAD_INTEGRITY_MISMATCH,
        ),
        (
            {"raw_payload": b""},
            DecodeStatus.REJECTED,
            DecodeErrorCode.EMPTY_PAYLOAD,
        ),
        (
            {"raw_payload": b"x" * (MAX_RAW_PAYLOAD_BYTES + 1)},
            DecodeStatus.REJECTED,
            DecodeErrorCode.PAYLOAD_TOO_LARGE,
        ),
        (
            {"content_type": "text/x-fixture; charset=utf-16"},
            DecodeStatus.UNSUPPORTED,
            DecodeErrorCode.UNSUPPORTED_CHARSET,
        ),
    ],
)
def test_common_validation_runs_before_handler(updates, status, code):
    class MustNotDecode:
        def decode(self, record, text):
            pytest.fail("Handler reached before passing common validation")

    registry = DecoderRegistry()
    registry.register("text/x-fixture", MustNotDecode())
    record = raw_record(b"fixture", "text/x-fixture").model_copy(update=updates)

    result = PayloadDecoder(registry).decode(record)

    assert result.status is status
    assert result.error_code is code
    assert result.payload is None
    assert result.raw_record is record


def test_strict_utf8_is_checked_before_handler():
    class MustNotDecode:
        def decode(self, record, text):
            pytest.fail("Handler received malformed UTF-8")

    registry = DecoderRegistry()
    registry.register("text/x-fixture", MustNotDecode())
    record = raw_record(b"\xff", "text/x-fixture")

    result = PayloadDecoder(registry).decode(record)

    assert result.status is DecodeStatus.REJECTED
    assert result.error_code is DecodeErrorCode.INVALID_ENCODING
    assert result.payload is None
