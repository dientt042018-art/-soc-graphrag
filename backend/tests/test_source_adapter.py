import json
from copy import deepcopy

import pytest
from test_payload_decoder import raw_record
from test_source_profiles import write_profile

from soc_graphrag.modules.normalization.decoder.service import PayloadDecoder
from soc_graphrag.modules.normalization.source_adapter import (
    AdaptErrorCode,
    AdaptStatus,
    SourceAdapterService,
)
from soc_graphrag.modules.normalization.source_adapter.registry import ProfileRegistry


def decoded(value):
    return PayloadDecoder().decode(raw_record(json.dumps(value).encode()))


def test_empty_configuration_preserves_exact_decoded_object(tmp_path):
    source = SourceAdapterService(ProfileRegistry.from_directory(tmp_path))
    value = decoded({"nested": [1]})
    result = source.adapt(value)
    assert result.status is AdaptStatus.BYPASSED
    assert result.decoded is value
    assert result.adapted_record is None and result.error_code is None


def test_unmatched_metadata_or_kind_bypasses_without_copy(tmp_path):
    write_profile(
        tmp_path,
        selector={
            "producer_hint": "some-other-producer",
            "payload_kind": "JSON_OBJECT",
        },
    )
    source = SourceAdapterService(ProfileRegistry.from_directory(tmp_path))
    for value in (
        decoded({"wrapper": {"a": 1}}),
        PayloadDecoder().decode(raw_record(b"text", "text/plain")),
    ):
        result = source.adapt(value)
        assert result.status is AdaptStatus.BYPASSED and result.decoded is value


def test_nested_extraction_preserves_provenance_from_snapshot(tmp_path):
    path = write_profile(
        tmp_path,
        adaptation={"payload_pointer": "/wrapper/0/~1", "output_kind": "JSON_OBJECT"},
    )
    registry = ProfileRegistry.from_directory(tmp_path)
    path.unlink()
    value = decoded({"wrapper": [{"/": {"items": [1]}}], "outside": True})
    before = deepcopy(value.payload.value)
    outcome = SourceAdapterService(registry).adapt(value)
    result = outcome.adapted_record
    assert outcome.status is AdaptStatus.ADAPTED
    assert result.raw_record is value.raw_record and result.decoded is value
    assert result.profile_reference is registry.profiles[0].reference
    assert result.payload_pointer == "/wrapper/0/~1"
    assert result.payload == {"items": [1]}
    result.payload["items"].append(2)
    assert value.payload.value == before


@pytest.mark.parametrize(
    ("data", "kind", "expected"),
    [
        ({}, "JSON_OBJECT", AdaptErrorCode.PAYLOAD_PATH_NOT_FOUND),
        ({"wrapper": None}, "JSON_OBJECT", AdaptErrorCode.PAYLOAD_KIND_MISMATCH),
        ({"wrapper": []}, "JSON_OBJECT", AdaptErrorCode.PAYLOAD_KIND_MISMATCH),
        ({"wrapper": "abc"}, "JSON_OBJECT", AdaptErrorCode.PAYLOAD_KIND_MISMATCH),
        ({"wrapper": "  "}, "TEXT", AdaptErrorCode.INVALID_ADAPTED_TEXT),
        ({"wrapper": ""}, "TEXT", AdaptErrorCode.INVALID_ADAPTED_TEXT),
        ({"wrapper": "a\x00b"}, "TEXT", AdaptErrorCode.INVALID_ADAPTED_TEXT),
    ],
)
def test_selected_rule_fails_closed(tmp_path, data, kind, expected):
    write_profile(
        tmp_path, adaptation={"payload_pointer": "/wrapper", "output_kind": kind}
    )
    result = SourceAdapterService(ProfileRegistry.from_directory(tmp_path)).adapt(
        decoded(data)
    )
    assert result.status is AdaptStatus.REJECTED and result.error_code is expected
    assert result.adapted_record is None and result.decoded is None


def test_ambiguous_profiles_report_config_error_before_extraction(tmp_path):
    write_profile(tmp_path, "one.json")
    write_profile(tmp_path, "two.json", profile_id="second.profile")
    result = SourceAdapterService(ProfileRegistry.from_directory(tmp_path)).adapt(
        decoded({})
    )
    assert result.status is AdaptStatus.CONFIGURATION_ERROR
    assert result.error_code is AdaptErrorCode.PROFILE_AMBIGUOUS


def test_upstream_decode_failure_does_not_adapt():
    value = PayloadDecoder().decode(raw_record(b"{"))
    result = SourceAdapterService(ProfileRegistry()).adapt(value)
    assert result.status is AdaptStatus.REJECTED
    assert result.error_code is AdaptErrorCode.UPSTREAM_DECODE_FAILED
