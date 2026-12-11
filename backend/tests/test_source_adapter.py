import hashlib
import json
from copy import deepcopy
from pathlib import Path

import pytest
from test_payload_decoder import raw_record
from test_source_profiles import write_profile

from soc_graphrag.modules.normalization.decoder.models import DecodeWarning, PayloadKind
from soc_graphrag.modules.normalization.decoder.service import PayloadDecoder
from soc_graphrag.modules.normalization.source_adapter import (
    AdaptErrorCode,
    AdaptStage,
    AdaptStatus,
    SourceAdapterService,
)
from soc_graphrag.modules.normalization.source_adapter.models import (
    ProfileSelectionResult,
    ProfileSelectionStatus,
    SelectionEvidence,
)
from soc_graphrag.modules.normalization.source_adapter.registry import ProfileRegistry
from soc_graphrag.modules.normalization.source_adapter.selector import ProfileSelector


def setup_service(
    directory, pointer, output_kind="JSON_OBJECT", input_kind="JSON_OBJECT"
):
    write_profile(
        directory,
        selector={"producer_hint": "fixture-producer", "payload_kind": input_kind},
        detection={},
        adaptation={"payload_pointer": pointer, "output_kind": output_kind},
        parser={"family": "text" if output_kind == "TEXT" else "structured"},
    )
    return SourceAdapterService(ProfileRegistry.from_directory(directory))


def decode_json(value):
    return PayloadDecoder().decode(raw_record(json.dumps(value).encode()))


def assert_rejected(result, stage, code):
    assert result.status is AdaptStatus.REJECTED
    assert result.stage is stage
    assert result.error_code is code
    assert result.adapted_record is None


def test_direct_json_preserves_provenance_and_isolates_mutations(tmp_path):
    path = write_profile(
        tmp_path,
        detection={"required_paths": ["/event/0"], "equals": {"/tag": "fixture"}},
        adaptation={"payload_pointer": "", "output_kind": "JSON_OBJECT"},
    )
    registry = ProfileRegistry.from_directory(tmp_path)
    raw = raw_record(b'\xef\xbb\xbf{"tag":"fixture","event":[{"fields":[1,2]}]}')
    decoded = PayloadDecoder().decode(raw)
    record_before = raw.model_dump()
    payload_before = deepcopy(decoded.payload.value)
    result = SourceAdapterService(registry).adapt(decoded)
    adapted = result.adapted_record

    assert result.status is AdaptStatus.ADAPTED
    assert result.stage is AdaptStage.ADAPTATION
    assert result.error_code is None
    assert adapted.decoded is decoded
    assert adapted.raw_record is raw
    assert adapted.raw_record_id == raw.raw_record_id
    assert adapted.raw_record.source is raw.source
    assert adapted.profile_reference is registry.profiles[0].reference
    assert (
        adapted.profile_reference.sha256
        == hashlib.sha256(path.read_bytes()).hexdigest()
    )
    assert adapted.payload_kind is PayloadKind.JSON_OBJECT
    assert adapted.payload_pointer == ""
    assert adapted.payload == payload_before
    assert adapted.producer_candidate == "fixture-log"
    assert adapted.parser_route is registry.profiles[0].profile.parser
    assert adapted.selection_evidence == SelectionEvidence(
        ("producer_hint", "source_type_hint"), PayloadKind.JSON_OBJECT, 1, 1
    )
    assert adapted.issues == (DecodeWarning.UTF8_BOM_REMOVED,)

    adapted.payload["event"][0]["fields"].append(3)
    adapted.payload["tag"] = "changed"
    assert decoded.payload.value == payload_before
    assert raw.model_dump() == record_before


def test_wrapped_json_uses_escaped_pointer_and_excludes_wrapper_metadata(tmp_path):
    pointer = "/wrapper/0/a~1b/~0event"
    service = setup_service(tmp_path, pointer)
    original = {
        "wrapper": [{"a/b": {"~event": {"details": {"items": [1]}}, "other": True}}],
        "metadata": {"ignored": True},
    }
    decoded = decode_json(original)
    result = service.adapt(decoded)
    adapted = result.adapted_record

    assert result.status is AdaptStatus.ADAPTED
    assert adapted.payload == {"details": {"items": [1]}}
    assert adapted.payload_kind is PayloadKind.JSON_OBJECT
    assert adapted.payload_pointer == pointer
    adapted.payload["details"]["items"].append(2)
    assert decoded.payload.value == original
    assert service.adapt(decoded).adapted_record.payload == {"details": {"items": [1]}}


@pytest.mark.parametrize("text", ["  Tiếng Việt\r\n\t", ' {"nested": true}\n'])
def test_json_string_projection_preserves_text_verbatim(tmp_path, text):
    service = setup_service(tmp_path, "/event/text", output_kind="TEXT")
    decoded = decode_json({"event": {"text": text}})
    result = service.adapt(decoded)

    assert result.status is AdaptStatus.ADAPTED
    assert result.adapted_record.payload == text
    assert result.adapted_record.payload_kind is PayloadKind.TEXT
    assert result.adapted_record.payload_pointer == "/event/text"
    assert result.adapted_record.parser_route.family == "text"


def test_direct_text_preserves_bom_line_endings_and_spaces(tmp_path):
    service = setup_service(tmp_path, "", output_kind="TEXT", input_kind="TEXT")
    text = "\ufeff  Tiếng Việt\r\nnext\n\t  "
    decoded = PayloadDecoder().decode(raw_record(text.encode(), "text/plain"))
    result = service.adapt(decoded)

    assert result.status is AdaptStatus.ADAPTED
    assert result.adapted_record.payload == text
    assert result.adapted_record.payload_kind is PayloadKind.TEXT
    assert result.adapted_record.payload_pointer == ""
    assert result.adapted_record.decoded is decoded
    assert result.adapted_record.issues == ()


@pytest.mark.parametrize(
    ("pointer", "document"),
    [
        ("/missing", {"event": {}}),
        ("/event/item", {"event": None}),
        ("/items/1", {"items": [{}]}),
        ("/items/-", {"items": [{}]}),
        ("/items/01", {"items": [{}]}),
    ],
)
def test_unresolvable_pointer_returns_adaptation_path_error(
    tmp_path, pointer, document
):
    service = setup_service(tmp_path, pointer)
    assert_rejected(
        service.adapt(decode_json(document)),
        AdaptStage.ADAPTATION,
        AdaptErrorCode.PAYLOAD_PATH_NOT_FOUND,
    )


@pytest.mark.parametrize(
    ("kind", "value"),
    [
        ("JSON_OBJECT", None),
        ("JSON_OBJECT", [{"fixture": 1}]),
        ("JSON_OBJECT", True),
        ("JSON_OBJECT", '{"fixture": 1}'),
        ("TEXT", None),
        ("TEXT", ["fixture"]),
        ("TEXT", {"fixture": 1}),
        ("TEXT", 7),
    ],
)
def test_kind_mismatch_returns_no_partial_adapted_record(tmp_path, kind, value):
    service = setup_service(tmp_path, "/event", output_kind=kind)
    result = service.adapt(decode_json({"event": value}))
    assert_rejected(result, AdaptStage.ADAPTATION, AdaptErrorCode.PAYLOAD_KIND_MISMATCH)


@pytest.mark.parametrize("text", ["", " \r\n\t\u2003", "before\x00after"])
def test_invalid_projected_text(tmp_path, text):
    service = setup_service(tmp_path, "/line", output_kind="TEXT")
    assert_rejected(
        service.adapt(decode_json({"line": text})),
        AdaptStage.ADAPTATION,
        AdaptErrorCode.INVALID_ADAPTED_TEXT,
    )


@pytest.mark.parametrize(
    ("case", "code"),
    [
        ("decoder", ProfileSelectionStatus.UPSTREAM_DECODE_FAILED),
        ("metadata", ProfileSelectionStatus.PROFILE_NOT_FOUND),
        ("kind", ProfileSelectionStatus.PAYLOAD_KIND_MISMATCH),
        ("structure", ProfileSelectionStatus.STRUCTURE_MISMATCH),
        ("ambiguity", ProfileSelectionStatus.PROFILE_AMBIGUOUS),
    ],
)
def test_selection_failures_never_call_adapter(tmp_path, case, code):
    class MustNotAdapt:
        def adapt(self, *_args):
            pytest.fail("Adapter ran after a selection failure")

    write_profile(tmp_path)
    payload = {"wrapper": {"entries": [0]}, "family": "test", "enabled": True}
    if case == "decoder":
        decoded = PayloadDecoder().decode(raw_record(b"{broken fixture"))
    elif case == "metadata":
        record = raw_record(b"{}")
        source = record.source.model_copy(update={"producer_hint": "unknown"})
        decoded = PayloadDecoder().decode(record.model_copy(update={"source": source}))
    elif case == "kind":
        decoded = PayloadDecoder().decode(raw_record(b"plain fixture", "text/plain"))
    elif case == "structure":
        decoded = decode_json({})
    else:
        write_profile(tmp_path, "another.json", profile_id="another")
        decoded = decode_json(payload)

    registry = ProfileRegistry.from_directory(tmp_path)
    result = SourceAdapterService(registry, adapter=MustNotAdapt()).adapt(decoded)
    assert_rejected(result, AdaptStage.SELECTION, code)


def test_new_fixture_dispatches_from_same_snapshot_without_reading_files(
    tmp_path, monkeypatch
):
    original = write_profile(
        tmp_path,
        "a.json",
        profile_id="decoy",
        detection={"equals": {"/tag": "other"}},
        adaptation={"payload_pointer": "/other", "output_kind": "JSON_OBJECT"},
    )
    chosen = write_profile(
        tmp_path,
        "z.json",
        profile_id="new-fixture",
        version="2.4",
        detection={"equals": {"/tag": "new"}},
        adaptation={"payload_pointer": "/content", "output_kind": "JSON_OBJECT"},
    )
    registry = ProfileRegistry.from_directory(tmp_path)
    service = SourceAdapterService(registry)
    decoded = decode_json(
        {"tag": "new", "content": {"picked": True}, "other": {"picked": False}}
    )
    original.unlink()
    chosen.write_bytes(b"{replaced")

    def unexpected_file_access(*_args, **_kwargs):
        pytest.fail("Adaptation re-read profile files")

    with monkeypatch.context() as patch:
        patch.setattr(Path, "open", unexpected_file_access)
        patch.setattr(Path, "iterdir", unexpected_file_access)
        result = service.adapt(decoded)
        assert result == service.adapt(decoded)

    adapted = result.adapted_record
    assert result.status is AdaptStatus.ADAPTED
    assert adapted.profile_reference is registry.get("new-fixture").reference
    assert adapted.profile_reference.version == "2.4"
    assert adapted.payload_pointer == "/content"
    assert adapted.payload == {"picked": True}


def test_adaptation_failure_does_not_try_nonselected_profile(tmp_path):
    write_profile(
        tmp_path,
        "a.json",
        profile_id="selected",
        detection={"equals": {"/tag": "selected"}},
        adaptation={"payload_pointer": "/missing", "output_kind": "JSON_OBJECT"},
    )
    write_profile(
        tmp_path,
        "z.json",
        profile_id="other",
        detection={"equals": {"/tag": "other"}},
        adaptation={"payload_pointer": "/available", "output_kind": "JSON_OBJECT"},
    )
    registry = ProfileRegistry.from_directory(tmp_path)
    result = SourceAdapterService(registry).adapt(
        decode_json({"tag": "selected", "available": {"would_work": True}})
    )
    assert_rejected(
        result, AdaptStage.ADAPTATION, AdaptErrorCode.PAYLOAD_PATH_NOT_FOUND
    )


@pytest.mark.parametrize("changed", [{"version": "7.0"}, {"sha256": "0" * 64}])
def test_matching_id_with_stale_reference_cannot_dispatch(
    tmp_path, monkeypatch, changed
):
    class MustNotAdapt:
        def adapt(self, *_args):
            pytest.fail("Adapter ran with a stale profile reference")

    write_profile(tmp_path)
    registry = ProfileRegistry.from_directory(tmp_path)
    stale = registry.profiles[0].reference.model_copy(update=changed)
    selection = ProfileSelectionResult(
        ProfileSelectionStatus.SELECTED,
        stale,
        SelectionEvidence(("producer_hint",), PayloadKind.JSON_OBJECT, 0, 0),
    )
    monkeypatch.setattr(ProfileSelector, "select", lambda _self, _decoded: selection)
    with pytest.raises(
        RuntimeError,
        match="^Selected profile reference does not match the registry snapshot$",
    ):
        SourceAdapterService(registry, adapter=MustNotAdapt()).adapt(decode_json({}))


def test_adaptation_failure_messages_leave_out_record_contents(tmp_path, caplog):
    service = setup_service(tmp_path, "/event", output_kind="TEXT")
    marker = "fixture-internal-marker"
    result = service.adapt(decode_json({"event": {"secret": marker}}))
    assert_rejected(result, AdaptStage.ADAPTATION, AdaptErrorCode.PAYLOAD_KIND_MISMATCH)
    assert marker not in repr(result)
    assert marker not in caplog.text
