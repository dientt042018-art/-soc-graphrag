import hashlib
import json
from dataclasses import FrozenInstanceError

import pytest
from pydantic import ValidationError

from soc_graphrag.modules.normalization.decoder.models import PayloadKind
from soc_graphrag.modules.normalization.source_adapter.json_pointer import (
    MAX_POINTER_CHARS,
    InvalidArrayIndex,
    InvalidJsonPointer,
    PointerResult,
    resolve_pointer,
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
        "adaptation": {"payload_pointer": "/wrapper", "output_kind": "JSON_OBJECT"},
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
    assert loaded.profile.model_dump(mode="json", exclude_none=True) == profile()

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

    for pointer in ("", "/" * (MAX_POINTER_CHARS + 1)):
        with pytest.raises(ProfileConfigError) as caught:
            load_profile(
                write_profile(
                    tmp_path,
                    adaptation={
                        "payload_pointer": pointer,
                        "output_kind": "JSON_OBJECT",
                    },
                )
            )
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
    dumped = loaded.profile.model_dump()
    dumped["adaptation"]["payload_pointer"] = "/edited"
    assert loaded.profile.adaptation.payload_pointer == "/wrapper"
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


@pytest.mark.parametrize("token", ["-", "-1", "01", "00", "+1", "one", "", "Ù¡", "*"])
def test_json_pointer_rejects_invalid_array_index_and_append(token):
    with pytest.raises(InvalidArrayIndex, match="array index"):
        resolve_pointer({"array": ["item"]}, "/array/" + token)
