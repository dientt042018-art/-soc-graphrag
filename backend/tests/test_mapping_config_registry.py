import json
from dataclasses import FrozenInstanceError
from hashlib import sha256

import pytest
from test_mapping_input_builder import builder as builder_fixture  # noqa: F401
from test_mapping_input_builder import context, producer_evidence, time_evidence
from test_mapping_input_builder import pipeline as parser_fixture  # noqa: F401

from soc_graphrag.cdm_core.contracts import (
    ConfigurationError,
    ReferenceStatus,
    SourceReference,
)
from soc_graphrag.cdm_core.resources import MAPPING_DIRECTORY
from soc_graphrag.cdm_core.schema_snapshot import load_schema
from soc_graphrag.modules.normalization.mapping import MappingRegistry

FLOW = "suricata/flow.yaml"
CASES = {
    FLOW: ("suricata.flow", "0.2.0", 4001, 6),
    "linux_auth/ssh_login_accepted.yaml": (
        "linux_auth.ssh_login_accepted",
        "0.1.2",
        3002,
        1,
    ),
    "ansible/host_facts.yaml": ("ansible.host_facts", "0.1.1", 5001, 2),
}


@pytest.fixture(scope="module")
def schema():
    return load_schema()


@pytest.fixture(scope="module")
def draft_snapshot(schema):
    return MappingRegistry.from_directory(schema=schema, allow_draft=True)


def flow_config():
    return json.loads((MAPPING_DIRECTORY / FLOW).read_bytes())


def save(directory, data, name="flow.yaml"):
    path = directory / name
    path.write_bytes(json.dumps(data).encode("utf-8"))
    return path


def test_soc_revisions_pin_bytes_and_share_schema_snapshot(draft_snapshot, schema):
    assert draft_snapshot.schema is schema
    assert len(draft_snapshot.mappings) == 3
    by_identity = {
        mapping.reference.mapping_id: mapping for mapping in draft_snapshot.mappings
    }
    for path, (identity, version, uid, activity) in CASES.items():
        prepared = by_identity[identity]
        ref = prepared.reference
        assert prepared.state == "draft"
        assert prepared.warnings == ()
        assert (ref.mapping_version, ref.class_uid, ref.activity_id, ref.type_uid) == (
            version,
            uid,
            activity,
            uid * 100 + activity,
        )
        assert (
            ref.config_sha256
            == sha256((MAPPING_DIRECTORY / path).read_bytes()).hexdigest()
        )
        assert draft_snapshot.get_prepared(ref) is prepared
    with pytest.raises(FrozenInstanceError):
        draft_snapshot.mappings = ()


def test_default_blocks_draft_and_approved_fixture_loads(schema, tmp_path):
    with pytest.raises(ConfigurationError) as rejected:
        MappingRegistry.from_directory(schema=schema)
    assert rejected.value.issue.code == "DRAFT_NOT_ALLOWED"

    config = flow_config()
    config["identity"]["state"] = "approved"  # Synthetic fixture only.
    config["identity"]["mapping_id"] = "fixture.new"
    config["match"]["producer_type"] = "new_fixture_source"
    save(tmp_path, config, "new.yml")
    snapshot = MappingRegistry.from_directory(tmp_path, schema=schema)
    assert snapshot.references[0].mapping_id == "fixture.new"
    assert snapshot.mappings[0].state == "approved"
    assert snapshot.mappings[0].producer_type == "new_fixture_source"


@pytest.mark.parametrize(
    ("section", "key", "value", "code"),
    [
        (("field_rules", 0), "to", "incorrect.path", "UNKNOWN_TARGET_PATH"),
        (("constants", 0), "value", 99999, "INVALID_ENUM_VALUE"),
        (
            ("quality_policy",),
            "required_targets",
            ["message"],
            "UNWRITTEN_QUALITY_TARGET",
        ),
        (("field_rules", 0), "inputs", ["record#/bad~9"], "INVALID_SOURCE_REFERENCE"),
        (
            ("field_rules", 0),
            "transforms",
            [{"name": "unknown_fixture"}],
            "UNKNOWN_TRANSFORM",
        ),
        (("identity",), "mapping_version", "1.0", "INVALID_MAPPING_VERSION"),
        (("identity",), "schema_version", "1.6.0", "INVALID_SCHEMA_VERSION"),
        (("target",), "activity_id", 999, "UNKNOWN_ACTIVITY"),
    ],
)
def test_preflight_rejects_bad_configuration(
    schema, tmp_path, section, key, value, code
):
    config = flow_config()
    part = config
    for segment in section:
        part = part[segment]
    part[key] = value
    save(tmp_path, config)
    with pytest.raises(ConfigurationError) as rejected:
        MappingRegistry.from_directory(tmp_path, schema=schema, allow_draft=True)
    assert rejected.value.issue.code == code


def test_empty_directory_and_malformed_yaml_fail(schema, tmp_path):
    with pytest.raises(ConfigurationError) as rejected:
        MappingRegistry.from_directory(tmp_path, schema=schema)
    assert rejected.value.issue.code == "MAPPING_DIRECTORY_EMPTY"
    path = tmp_path / "malformed.yaml"
    path.write_bytes(b"identity: [")
    with pytest.raises(ConfigurationError) as rejected:
        MappingRegistry.from_directory(tmp_path, schema=schema, allow_draft=True)
    assert rejected.value.issue.code == "INVALID_YAML"


@pytest.mark.parametrize(
    ("duplicate_version", "code"),
    [("0.2.0", "DUPLICATE_MAPPING_ID"), ("0.3.0", "MULTIPLE_ACTIVE_VERSIONS")],
)
def test_duplicate_identity_or_active_revision_fails(
    schema, tmp_path, duplicate_version, code
):
    config = flow_config()
    save(tmp_path, config)
    config["identity"]["mapping_version"] = duplicate_version
    config["target"]["product"]["name"] = "Different bytes"
    save(tmp_path, config, "other.yaml")
    with pytest.raises(ConfigurationError) as rejected:
        MappingRegistry.from_directory(tmp_path, schema=schema, allow_draft=True)
    assert rejected.value.issue.code == code


def test_snapshot_does_not_read_again_or_expose_mutable_config(schema, tmp_path):
    config = flow_config()
    path = save(tmp_path, config)
    snapshot = MappingRegistry.from_directory(tmp_path, schema=schema, allow_draft=True)
    ref = snapshot.references[0]
    prepared = snapshot.get_prepared(ref)
    original = prepared.config.target.product.name
    prepared.config.target.product.name = "Changed detached copy"
    config["target"]["product"]["name"] = "Changed file"
    save(tmp_path, config)
    new_snapshot = MappingRegistry.from_directory(
        tmp_path, schema=schema, allow_draft=True
    )
    assert new_snapshot.references[0].config_sha256 != ref.config_sha256
    assert new_snapshot.get_prepared(ref) is None
    path.unlink()
    assert snapshot.get_prepared(ref).config.target.product.name == original
    assert snapshot.classifier().index.candidates("suricata", "flow") == (prepared,)


def test_protocol_lookup_and_guard_from_prepared_mapping(draft_snapshot):
    from soc_graphrag.cdm_core.mapping_engine.conditions import CompiledCondition
    from soc_graphrag.cdm_core.mapping_engine.transform_executor import (
        TransformExecutor,
    )
    from soc_graphrag.cdm_core.mapping_engine.transform_runtime_types import (
        TransformInput,
        TransformStatus,
    )

    mapping = next(
        item for item in draft_snapshot.mappings if item.producer_type == "suricata"
    )
    rules = {rule.id: rule for rule in mapping.config.field_rules}
    lookup = rules["S8"].transforms
    executor = TransformExecutor()
    for token, protocol in (
        ("icmpv6", 58),
        ("IPv6-ICMP", 58),
        ("TCP", 6),
        ("UDP", 17),
        ("SCTP", 132),
    ):
        result = executor.execute((TransformInput.from_value(token),), lookup)
        assert result.status is TransformStatus.SUCCESS
        assert result.value == protocol
        for rule in (rules["S6"], rules["S7"]):
            (condition,) = rule.when
            assert CompiledCondition.from_spec(condition).matches(token) is (
                protocol != 58
            )


def test_ambiguous_mappings_never_select_by_order(
    schema,
    tmp_path,
    builder_fixture,  # noqa: F811
    parser_fixture,  # noqa: F811
):
    config = flow_config()
    save(tmp_path, config)
    config["identity"]["mapping_id"] = "fixture.also_matches"
    config["match"]["priority"] = 10
    save(tmp_path, config, "other.yaml")
    snapshot = MappingRegistry.from_directory(tmp_path, schema=schema, allow_draft=True)
    parsed = parser_fixture("suricata")
    evidence = producer_evidence(parsed.parsed_record)
    built = builder_fixture.build(parsed, context(producer=evidence))
    result = snapshot.classifier().classify(
        built.mapping_input.model_dump(exclude_unset=True)
    )
    assert result.status == "RULE_CONFLICT"
    assert result.selected_mapping_ref is None
    assert set(result.matched_mapping_ids) == {"fixture.also_matches", "suricata.flow"}


@pytest.mark.parametrize(
    ("producer", "expected_target", "paths"),
    [
        (
            "suricata",
            (4001, 6),
            ("record#/proto", "record#/flow/bytes_toserver", "record#/timestamp"),
        ),
        (
            "openssh",
            (3002, 1),
            (
                "record#/method",
                "record#/user",
                "record#/address",
                "record#/port",
                "record#/timestamp_text",
                "context#/trusted_time_context",
            ),
        ),
        (
            "ansible",
            (5001, 2),
            (
                "record#/hostname",
                "record#/default_ipv4/address",
                "record#/distribution",
                "record#/date_time/iso8601",
            ),
        ),
    ],
)
def test_classification_and_references_match_builder(
    draft_snapshot,
    builder_fixture,  # noqa: F811
    parser_fixture,  # noqa: F811
    producer,
    expected_target,
    paths,
):
    parsed = parser_fixture(producer)
    evidence = producer_evidence(parsed.parsed_record)
    attestation = (
        time_evidence(parsed.parsed_record, year=2022, utc_offset="+00:00")
        if producer == "openssh"
        else None
    )
    engine = draft_snapshot.classifier()
    unverified = builder_fixture.build(parsed, context())
    assert (
        engine.classify(unverified.mapping_input.model_dump(exclude_unset=True)).status
        == "CLASSIFIED"
    )
    assert unverified.source_evidence.attribution_refs == ()
    envelope = builder_fixture.build(
        parsed, context(producer=evidence, time=attestation)
    ).mapping_input
    result = engine.classify(envelope.model_dump(exclude_unset=True))
    assert result.status == "CLASSIFIED"
    ref = result.selected_mapping_ref
    assert (ref.class_uid, ref.activity_id) == expected_target

    prepared = draft_snapshot.get_prepared(ref)
    config = prepared.config
    declared = {path for rule in config.field_rules for path in rule.inputs}
    declared.update(rule.from_ref for rule in config.unmapped_policy.allow)
    assert set(paths) <= declared
    data = envelope.parsed_record.data
    source_context = envelope.source_context.model_dump(exclude_unset=True)
    assert all(
        SourceReference.parse(path).resolve(data, source_context).status
        is ReferenceStatus.FOUND
        for path in paths
    )
    if producer == "openssh":
        missing = unverified.mapping_input.source_context.model_dump(exclude_unset=True)
        assert "trusted_time_context" not in missing
        assert set(config.quality_policy.required_targets) == {
            "time",
            "user.name",
            "src_endpoint.ip",
        }
    if producer == "ansible":
        assert data == parsed.parsed_record.data
        assert "ansible_hostname" not in data
