"""KG.08R.1-FIX: allow reviewed versions without relaxing identity checks."""

from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace

import pytest

from soc_graphrag.modules.normalization.decoder.models import PayloadKind
from soc_graphrag.modules.normalization.mapping_input.source_context import (
    approval_channel,
    match_channel,
)
from soc_graphrag.modules.normalization.parsers.models import (
    ParserConfigReference,
    ParserReference,
    RecordKind,
)

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize(
    ("producer", "channel", "config_id", "family", "kind", "rule", "version", "accepted"),
    [
        (
            "openssh",
            "syslog_text",
            "openssh.auth.accepted",
            "text",
            PayloadKind.TEXT,
            "openssh.accepted.password",
            "1.0.0",
            True,
        ),
        (
            "openssh",
            "syslog_text",
            "openssh.auth.accepted",
            "text",
            PayloadKind.TEXT,
            "openssh.accepted.publickey",
            "1.0.1",
            True,
        ),
        (
            "openssh",
            "syslog_text",
            "openssh.auth.accepted",
            "text",
            PayloadKind.TEXT,
            "openssh.accepted.password",
            "1.0.2",
            False,
        ),
        (
            "suricata",
            "eve_json",
            "suricata.eve.flow",
            "structured",
            PayloadKind.JSON_OBJECT,
            "suricata.flow",
            "1.0.0",
            True,
        ),
        (
            "suricata",
            "eve_json",
            "suricata.eve.flow",
            "structured",
            PayloadKind.JSON_OBJECT,
            "suricata.flow",
            "1.0.1",
            False,
        ),
        (
            "ansible",
            "gathered_facts_json",
            "ansible.facts.host",
            "structured",
            PayloadKind.JSON_OBJECT,
            "ansible.host-facts",
            "1.0.1",
            False,
        ),
    ],
)
def test_channel_version_policy(
    producer, channel, config_id, family, kind, rule, version, accepted
):
    # Minimal synthetic record: exercises channel selection, not raw integrity.
    config = ParserConfigReference(config_id=config_id, version=version, sha256="a" * 64)
    implementation = ParserReference(
        family=family, implementation_id=f"{family}.generic", version="1.0.0"
    )
    args = dict(
        source_type=channel,
        producer=producer,
        config=config,
        implementation=implementation,
        semantic_rule=rule,
    )
    assert approval_channel(**args) is accepted
    record = SimpleNamespace(
        parser_config_reference=config,
        parser_reference=implementation,
        decoded=SimpleNamespace(payload=SimpleNamespace(kind=kind)),
        kind=RecordKind.PHYSICAL_RECORD,
        adapted=None,
        mapping_source_type=channel,
        raw_record=SimpleNamespace(source=SimpleNamespace(producer_hint=producer)),
    )
    assert (match_channel(record) is not None) is accepted
    assert not approval_channel(**{**args, "semantic_rule": "fixture.wrong-rule"})
    assert not approval_channel(
        **{
            **args,
            "implementation": implementation.model_copy(update={"version": "9.9.9"}),
        }
    )


def test_graph_extraction_accepts_only_reviewed_ssh_mapping():
    from soc_graphrag.cdm_core.contracts import MappingReference
    from soc_graphrag.modules.knowledge_graph.extraction.profiles import select_profile

    raw = (ROOT / "resources/mapping_configs/linux_auth/ssh_login_accepted.yaml").read_bytes()
    lf = raw.replace(b"\r\n", b"\n")
    for version, digest in (
        ("0.1.3", sha256(lf).hexdigest()),
        ("0.1.3", sha256(lf.replace(b"\n", b"\r\n")).hexdigest()),
        ("0.1.2", "0d91cd0af49d570156a726f9f00f134b1b1d864a9ac5a85240ea0195ea49bc81"),
        ("0.1.1", "0405f018f95be35f8cff17d3e668a8eef98ea3797746eddd9350192faaf04d96"),
    ):
        ref = MappingReference(
            mapping_id="linux_auth.ssh_login_accepted",
            mapping_version=version,
            config_sha256=digest,
            config_format_version=1,
            schema_version="1.7.0",
            class_uid=3002,
            activity_id=1,
            type_uid=300201,
        )
        profile = select_profile("1.7.0", ref)
        assert profile is not None
        assert profile.reference.profile_id == "ocsf.authentication.logon"
        assert select_profile(
            "1.7.0", ref.model_copy(update={"config_sha256": "0" * 64})
        ) is None
        assert select_profile(
            "1.7.0", ref.model_copy(update={"mapping_version": "9.9.9"})
        ) is None
        assert select_profile("1.7.0", ref.model_copy(update={"activity_id": 2})) is None
        assert select_profile("9.9.9", ref) is None
