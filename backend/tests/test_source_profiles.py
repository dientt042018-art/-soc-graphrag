import hashlib
import json
from dataclasses import FrozenInstanceError
from pathlib import Path

import pytest
from pydantic import ValidationError
from test_payload_decoder import raw_record

from soc_graphrag.modules.normalization.decoder.models import PayloadKind
from soc_graphrag.modules.normalization.decoder.service import PayloadDecoder
from soc_graphrag.modules.normalization.source_adapter.json_pointer import (
    MAX_POINTER_CHARS,
    InvalidArrayIndex,
    InvalidJsonPointer,
    PointerResult,
    resolve_pointer,
)
from soc_graphrag.modules.normalization.source_adapter.models import (
    MAX_DETECTION_RULES,
    ProfileSelectionStatus,
    SelectionEvidence,
)
from soc_graphrag.modules.normalization.source_adapter.profile_loader import (
    MAX_PROFILE_BYTES,
    ProfileConfigError,
    ProfileConfigErrorCode,
    load_profile,
)
from soc_graphrag.modules.normalization.source_adapter.registry import (
    MAX_PROFILES,
    ProfileRegistry,
)
from soc_graphrag.modules.normalization.source_adapter.selector import ProfileSelector


def profile(**overrides):
    return {
        "schema_version": 1,
        "profile_id": "fixture.profile",
        "version": "1.0.0",
        "selector": {
            "producer_hint": "fixture-producer",
            "source_type_hint": "fixture-type",
            "payload_kind": "JSON_OBJECT",
        },
        "detection": {
            "required_paths": ["/wrapper/entries/0"],
            "equals": {"/family": "test", "/enabled": True},
        },
        "adaptation": {"payload_pointer": "/wrapper", "output_kind": "JSON_OBJECT"},
        "producer_candidate": "fixture-log",
        "parser": {"family": "structured", "parser_config_id": "fixture-parser"},
        **overrides,
    }


def write_profile(directory, name="fixture.json", **overrides):
    path = directory / name
    path.write_bytes(json.dumps(profile(**overrides), ensure_ascii=False).encode())
    return path


def text_profile(**overrides):
    return {
        "selector": {"producer_hint": "fixture-producer", "payload_kind": "TEXT"},
        "adaptation": {"payload_pointer": "", "output_kind": "TEXT"},
        "detection": {},
        "parser": {"family": "text"},
        **overrides,
    }


def decode_json(value):
    return PayloadDecoder().decode(raw_record(json.dumps(value).encode()))


def assert_status(result, status):
    assert result.status is status
    assert result.reason_code is status
    assert result.profile_reference is None
    assert result.evidence is None


def test_load_valid_profile_hashes_exact_file_bytes(tmp_path):
    path = tmp_path / "profile.json"
    wire = (json.dumps(profile(), indent=2) + "\r\n").encode()
    path.write_bytes(wire)
    loaded = load_profile(path)

    assert loaded.profile.schema_version == 1
    assert loaded.reference.profile_id == loaded.profile.profile_id == "fixture.profile"
    assert loaded.reference.version == loaded.profile.version == "1.0.0"
    assert loaded.reference.sha256 == hashlib.sha256(wire).hexdigest()
    assert loaded.profile.selector.payload_kind is PayloadKind.JSON_OBJECT
    assert loaded.profile.adaptation.payload_pointer == "/wrapper"
    assert loaded.profile.producer_candidate == "fixture-log"
    assert loaded.profile.parser.parser_config_id == "fixture-parser"
    assert loaded.profile.model_dump(mode="json") == profile()

    path.write_bytes(wire + b" ")
    assert load_profile(path).reference.sha256 != loaded.reference.sha256
    assert load_profile(path).profile == loaded.profile


@pytest.mark.parametrize(
    ("changes", "code"),
    [
        ({"schema_version": 2}, ProfileConfigErrorCode.UNSUPPORTED_SCHEMA_VERSION),
        ({"schema_version": "1"}, ProfileConfigErrorCode.UNSUPPORTED_SCHEMA_VERSION),
        ({"schema_version": True}, ProfileConfigErrorCode.UNSUPPORTED_SCHEMA_VERSION),
        ({"schema_version": 1.0}, ProfileConfigErrorCode.UNSUPPORTED_SCHEMA_VERSION),
        ({"profile_id": "bad id"}, ProfileConfigErrorCode.INVALID_PROFILE),
        ({"profile_id": "../outside"}, ProfileConfigErrorCode.INVALID_PROFILE),
        ({"profile_id": ""}, ProfileConfigErrorCode.INVALID_PROFILE),
        ({"version": "v1"}, ProfileConfigErrorCode.INVALID_PROFILE),
        ({"version": "1.01"}, ProfileConfigErrorCode.INVALID_PROFILE),
        ({"version": 1}, ProfileConfigErrorCode.INVALID_PROFILE),
        ({"surplus": "fixture"}, ProfileConfigErrorCode.INVALID_PROFILE),
        (
            {"selector": {"payload_kind": "TEXT"}},
            ProfileConfigErrorCode.INVALID_PROFILE,
        ),
        (
            {"selector": {"producer_hint": " ", "payload_kind": "TEXT"}},
            ProfileConfigErrorCode.INVALID_PROFILE,
        ),
        (
            {"selector": {"producer_hint": 1, "payload_kind": "JSON_OBJECT"}},
            ProfileConfigErrorCode.INVALID_PROFILE,
        ),
        (
            {
                "selector": {
                    "producer_hint": "fixture-producer",
                    "payload_kind": "ARRAY",
                }
            },
            ProfileConfigErrorCode.INVALID_PROFILE,
        ),
        (
            {
                "selector": {
                    "producer_hint": "fixture-producer",
                    "payload_kind": "JSON_OBJECT",
                    "extra": 1,
                }
            },
            ProfileConfigErrorCode.INVALID_PROFILE,
        ),
        (
            {"detection": {"equals": {"/a": {"b": 1}}}},
            ProfileConfigErrorCode.INVALID_PROFILE,
        ),
        ({"detection": {"equals": {"/a": []}}}, ProfileConfigErrorCode.INVALID_PROFILE),
        (
            {"detection": {"equals": {"/~2": None}}},
            ProfileConfigErrorCode.INVALID_PROFILE,
        ),
        (
            {"detection": {"required_paths": ["abc"]}},
            ProfileConfigErrorCode.INVALID_PROFILE,
        ),
        (
            {"detection": {"required_paths": "str"}},
            ProfileConfigErrorCode.INVALID_PROFILE,
        ),
        (
            {"adaptation": {"payload_pointer": "#/a", "output_kind": "JSON_OBJECT"}},
            ProfileConfigErrorCode.INVALID_PROFILE,
        ),
        (
            {"parser": {"family": "invalid family"}},
            ProfileConfigErrorCode.INVALID_PROFILE,
        ),
        (
            {"parser": {"family": "text", "parser_config_id": 1}},
            ProfileConfigErrorCode.INVALID_PROFILE,
        ),
        ({"producer_candidate": "  "}, ProfileConfigErrorCode.INVALID_PROFILE),
        (
            text_profile(detection={"required_paths": ["/a"]}),
            ProfileConfigErrorCode.INVALID_PROFILE,
        ),
        (
            text_profile(detection={"equals": {"": "a"}}),
            ProfileConfigErrorCode.INVALID_PROFILE,
        ),
        (
            text_profile(adaptation={"payload_pointer": "/a", "output_kind": "TEXT"}),
            ProfileConfigErrorCode.INVALID_PROFILE,
        ),
        (
            text_profile(
                adaptation={"payload_pointer": "", "output_kind": "JSON_OBJECT"}
            ),
            ProfileConfigErrorCode.INVALID_PROFILE,
        ),
    ],
)
def test_rejects_invalid_profile_configuration(tmp_path, changes, code):
    path = write_profile(tmp_path, **changes)
    with pytest.raises(ProfileConfigError) as caught:
        load_profile(path)
    assert caught.value.code is code
    assert caught.value.path == path
    assert str(caught.value) == code.value


@pytest.mark.parametrize(
    ("wire", "code"),
    [
        (b"\xff", ProfileConfigErrorCode.INVALID_ENCODING),
        (b"\xef\xbb\xbf{}", ProfileConfigErrorCode.INVALID_JSON),
        (
            b'{"hidden":"fixture", "hidden":2}',
            ProfileConfigErrorCode.DUPLICATE_JSON_KEY,
        ),
        (
            rb'{"detection":{"equals":{"/a":1,"/\u0061":2}}}',
            ProfileConfigErrorCode.DUPLICATE_JSON_KEY,
        ),
        (b'{"number":NaN}', ProfileConfigErrorCode.INVALID_JSON),
        (b'{"number":Infinity}', ProfileConfigErrorCode.INVALID_JSON),
        (b'{"number":-Infinity}', ProfileConfigErrorCode.INVALID_JSON),
        (b'{"number":1e9999}', ProfileConfigErrorCode.INVALID_JSON),
        (b"{}{}", ProfileConfigErrorCode.INVALID_JSON),
    ],
)
def test_strict_json_reader_reports_safe_config_error(tmp_path, wire, code):
    path = tmp_path / "fixture.json"
    path.write_bytes(wire)
    with pytest.raises(ProfileConfigError) as caught:
        load_profile(path)
    assert caught.value.code is code
    assert str(caught.value) == code.value


def test_limits_and_unreadable_config(tmp_path):
    path = tmp_path / "fixture.json"
    with pytest.raises(ProfileConfigError) as caught:
        load_profile(path)
    assert caught.value.code is ProfileConfigErrorCode.IO_ERROR

    valid = json.dumps(profile()).encode()
    path.write_bytes(valid.ljust(MAX_PROFILE_BYTES, b" "))
    assert load_profile(path).profile.profile_id == "fixture.profile"
    path.write_bytes(valid.ljust(MAX_PROFILE_BYTES + 1, b" "))
    with pytest.raises(ProfileConfigError) as caught:
        load_profile(path)
    assert caught.value.code is ProfileConfigErrorCode.LIMIT_EXCEEDED

    paths = [f"/items/{index}" for index in range(MAX_DETECTION_RULES - 1)]
    valid_rules = {"required_paths": paths, "equals": {"/flag": None}}
    assert len(
        load_profile(
            write_profile(tmp_path, detection=valid_rules)
        ).profile.detection.required_paths
    ) == len(paths)
    for invalid in (
        {"detection": {**valid_rules, "equals": {"/flag": None, "/other": 1}}},
        {
            "adaptation": {
                "payload_pointer": "/" * (MAX_POINTER_CHARS + 1),
                "output_kind": "JSON_OBJECT",
            }
        },
    ):
        with pytest.raises(ProfileConfigError) as caught:
            load_profile(write_profile(tmp_path, **invalid))
        assert caught.value.code is ProfileConfigErrorCode.INVALID_PROFILE


def test_registry_rejects_invalid_batch_and_duplicate_id_across_versions(tmp_path):
    write_profile(tmp_path, "a.json")
    invalid = tmp_path / "b.json"
    invalid.write_bytes(b'{"unclosed":')
    with pytest.raises(ProfileConfigError) as caught:
        ProfileRegistry.from_directory(tmp_path)
    assert caught.value.path == invalid
    assert caught.value.code is ProfileConfigErrorCode.INVALID_JSON

    write_profile(tmp_path, "b.json", version="2.0")
    with pytest.raises(ProfileConfigError) as caught:
        ProfileRegistry.from_directory(tmp_path)
    assert caught.value.code is ProfileConfigErrorCode.DUPLICATE_PROFILE_ID


def test_registry_caps_number_of_profiles(tmp_path):
    for index in range(MAX_PROFILES + 1):
        (tmp_path / f"{index}.json").touch()
    with pytest.raises(ProfileConfigError) as caught:
        ProfileRegistry.from_directory(tmp_path)
    assert caught.value.code is ProfileConfigErrorCode.LIMIT_EXCEEDED


def test_registry_is_ordered_immutable_and_owns_snapshot(tmp_path):
    write_profile(tmp_path, "a.json", profile_id="z-fixture")
    path = write_profile(tmp_path, "b.JSON", profile_id="a-fixture")
    (tmp_path / "notes.txt").write_text("not a profile")
    registry = ProfileRegistry.from_directory(tmp_path)
    assert tuple(item.reference.profile_id for item in registry.profiles) == (
        "a-fixture",
        "z-fixture",
    )
    loaded = registry.get("a-fixture")
    assert loaded is registry.profiles[0]
    assert registry.get("missing") is None
    with pytest.raises(FrozenInstanceError):
        registry.profiles = ()
    with pytest.raises(FrozenInstanceError):
        loaded.profile = registry.profiles[1].profile
    with pytest.raises(ValidationError):
        loaded.profile.selector.producer_hint = "modified"
    with pytest.raises(TypeError):
        loaded.profile.detection.equals["/family"] = "modified"
    dumped = loaded.profile.model_dump()
    dumped["detection"]["equals"]["/family"] = "edited copy"
    assert loaded.profile.detection.equals["/family"] == "test"
    path.write_bytes(b"changed")
    assert registry.get("a-fixture") is loaded
    assert loaded.reference.sha256 != hashlib.sha256(path.read_bytes()).hexdigest()


def test_json_pointer_root_nested_array_escapes_and_null():
    document = {
        "wrapper": [{"~1/a": None}],
        "": "empty key",
        "-": "literal object key",
        "*": "literal wildcard character",
    }
    assert resolve_pointer(document, "") is document
    assert resolve_pointer(document, "/wrapper/0/~01~1a") is None
    assert resolve_pointer(document, "/wrapper/0/missing") is PointerResult.MISSING
    assert resolve_pointer(document, "/wrapper/9") is PointerResult.MISSING
    assert (
        resolve_pointer(document, "/wrapper/0/~01~1a/anything") is PointerResult.MISSING
    )
    assert resolve_pointer(document, "/") == "empty key"
    assert resolve_pointer(document, "/-") == "literal object key"
    assert resolve_pointer(document, "/*") == "literal wildcard character"
    assert resolve_pointer(document, "/wrapper/" + "9" * 500) is PointerResult.MISSING


@pytest.mark.parametrize(
    "pointer",
    ["missing-slash", "/~", "/~2", "#/a", "/" * (MAX_POINTER_CHARS + 1), "/\ud800"],
)
def test_json_pointer_rejects_invalid_syntax(pointer):
    with pytest.raises(InvalidJsonPointer, match="^Invalid JSON Pointer$"):
        resolve_pointer({}, pointer)


@pytest.mark.parametrize("token", ["-", "-1", "01", "00", "+1", "one", "", "١", "*"])
def test_json_pointer_rejects_invalid_array_index_and_append(token):
    with pytest.raises(InvalidArrayIndex, match="array index"):
        resolve_pointer({"array": ["item"]}, "/array/" + token)


def test_selector_uses_archived_metadata_and_original_document(tmp_path):
    path = write_profile(tmp_path)
    registry = ProfileRegistry.from_directory(tmp_path)
    data = {"wrapper": {"entries": [None]}, "family": "test", "enabled": True}
    decoded = decode_json(data)
    raw_before = decoded.raw_record.model_dump()
    selector = ProfileSelector(registry)

    result = selector.select(decoded)
    assert result.status is result.reason_code is ProfileSelectionStatus.SELECTED
    assert result.profile_reference == load_profile(path).reference
    assert result.evidence == SelectionEvidence(
        ("producer_hint", "source_type_hint"), PayloadKind.JSON_OBJECT, 1, 2
    )
    assert selector.select(decoded) == result
    assert decoded.payload.value == data
    assert decoded.raw_record.model_dump() == raw_before

    for hint in (
        {"producer_hint": "unrelated"},
        {"producer_hint": "Fixture-producer"},
        {"source_type_hint": "unrelated"},
        {"source_type_hint": None},
    ):
        changed = decoded.raw_record.model_copy(
            update={"source": decoded.raw_record.source.model_copy(update=hint)}
        )
        assert_status(
            selector.select(PayloadDecoder().decode(changed)),
            ProfileSelectionStatus.PROFILE_NOT_FOUND,
        )


def test_kind_mismatch_and_no_metadata_fallback(tmp_path):
    write_profile(tmp_path)
    write_profile(
        tmp_path,
        "other.json",
        **text_profile(
            profile_id="other",
            selector={"source_type_hint": "another-type", "payload_kind": "TEXT"},
        ),
    )
    selector = ProfileSelector(ProfileRegistry.from_directory(tmp_path))
    assert_status(
        selector.select(PayloadDecoder().decode(raw_record(b"any text", "text/plain"))),
        ProfileSelectionStatus.PAYLOAD_KIND_MISMATCH,
    )


@pytest.mark.parametrize(
    ("expected", "actual", "selected"),
    [
        (True, 1, False),
        (1, True, False),
        (1, 1.0, False),
        (1.0, 1, False),
        ("1", 1, False),
        (None, None, True),
        (1.0, 1.0, True),
        (False, False, True),
    ],
)
def test_scalar_detection_requires_exact_value_and_type(
    tmp_path, expected, actual, selected
):
    write_profile(tmp_path, detection={"equals": {"/value": expected}})
    registry = ProfileRegistry.from_directory(tmp_path)
    profile_value = registry.profiles[0].profile.detection.equals["/value"]
    assert type(profile_value) is type(expected)
    selector = ProfileSelector(registry)
    result = selector.select(decode_json({"value": actual}))
    if selected:
        assert result.status is ProfileSelectionStatus.SELECTED
    else:
        assert_status(result, ProfileSelectionStatus.STRUCTURE_MISMATCH)


def test_detection_and_paths_distinguish_missing_null_and_invalid_index(tmp_path):
    write_profile(
        tmp_path,
        detection={"required_paths": ["/entries/0"], "equals": {"/extra": None}},
    )
    selector = ProfileSelector(ProfileRegistry.from_directory(tmp_path))
    assert (
        selector.select(decode_json({"entries": [None], "extra": None})).status
        is ProfileSelectionStatus.SELECTED
    )
    for value in ({"entries": [None]}, {"extra": None}, {"entries": [], "extra": None}):
        assert_status(
            selector.select(decode_json(value)),
            ProfileSelectionStatus.STRUCTURE_MISMATCH,
        )

    write_profile(tmp_path, detection={"required_paths": ["/entries/01"]})
    selector = ProfileSelector(ProfileRegistry.from_directory(tmp_path))
    assert_status(
        selector.select(decode_json({"entries": [1, 2]})),
        ProfileSelectionStatus.STRUCTURE_MISMATCH,
    )
    assert (
        selector.select(decode_json({"entries": {"01": True}})).status
        is ProfileSelectionStatus.SELECTED
    )


def test_ambiguous_matches_have_no_winner(tmp_path):
    write_profile(tmp_path, "z.json")
    write_profile(tmp_path, "a.json", profile_id="another")
    registry = ProfileRegistry.from_directory(tmp_path)
    decoded = decode_json(
        {"wrapper": {"entries": [0]}, "family": "test", "enabled": True}
    )
    result = ProfileSelector(registry).select(decoded)
    assert_status(result, ProfileSelectionStatus.PROFILE_AMBIGUOUS)
    assert result == ProfileSelector(
        ProfileRegistry(reversed(registry.profiles))
    ).select(decoded)
    assert_status(
        ProfileSelector(ProfileRegistry()).select(decoded),
        ProfileSelectionStatus.PROFILE_NOT_FOUND,
    )


def test_text_profile_without_detection_only_selects_parser_route(tmp_path):
    path = tmp_path / "text.json"
    document = profile(**text_profile())
    del document["detection"]
    path.write_text(json.dumps(document), encoding="utf-8")
    registry = ProfileRegistry.from_directory(tmp_path)
    decoded = PayloadDecoder().decode(
        raw_record(b"arbitrary fixture text", "text/plain")
    )
    result = ProfileSelector(registry).select(decoded)
    assert result.status is ProfileSelectionStatus.SELECTED
    assert result.evidence == SelectionEvidence(
        ("producer_hint",), PayloadKind.TEXT, 0, 0
    )
    selected = registry.get(result.profile_reference.profile_id)
    assert selected.profile.parser.family == "text"
    assert selected.profile.producer_candidate == "fixture-log"
    assert "VERIFIED" not in repr(result)


def test_upstream_failure_stops_before_registry_lookup(monkeypatch):
    decoded = PayloadDecoder().decode(raw_record(b"{invalid"))
    selector = ProfileSelector(ProfileRegistry())

    def unexpected_lookup(_registry):
        pytest.fail("Registry accessed after decoder failure")

    monkeypatch.setattr(ProfileRegistry, "profiles", property(unexpected_lookup))
    result = selector.select(decoded)
    assert_status(result, ProfileSelectionStatus.UPSTREAM_DECODE_FAILED)
    assert "invalid" not in repr(result)


def test_new_config_selects_using_snapshot_without_file_access(tmp_path, monkeypatch):
    path = write_profile(
        tmp_path,
        "new-fixture.json",
        profile_id="new-fixture",
        **text_profile(
            selector={"source_type_hint": "new-fixture-hint", "payload_kind": "TEXT"}
        ),
    )
    registry = ProfileRegistry.from_directory(tmp_path)
    selector = ProfileSelector(registry)
    record = raw_record(b"fixture", "text/plain")
    archived = record.source.model_copy(update={"source_type_hint": "new-fixture-hint"})
    decoded = PayloadDecoder().decode(record.model_copy(update={"source": archived}))
    path.unlink()

    def unexpected_file_access(*_args, **_kwargs):
        pytest.fail("Selector re-read the profile directory")

    with monkeypatch.context() as patch:
        patch.setattr(Path, "open", unexpected_file_access)
        patch.setattr(Path, "iterdir", unexpected_file_access)
        chosen = selector.select(decoded)
        assert chosen == selector.select(decoded)
    assert chosen.status is ProfileSelectionStatus.SELECTED
    assert chosen.profile_reference.profile_id == "new-fixture"
    assert chosen.evidence.metadata_fields == ("source_type_hint",)
