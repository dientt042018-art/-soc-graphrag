from dataclasses import dataclass

from ..decoder.models import PayloadKind
from ..parsers.models import (
    ParsedRecord,
    ParserConfigReference,
    ParserReference,
    RecordKind,
)

SOURCE_TYPE_POLICY = "soc.source-channel"
SOURCE_TYPE_POLICY_VERSION = "1.2.0"


@dataclass(frozen=True, slots=True)
class SourceChannel:
    source_type: str
    producer: str
    config_id: str
    family: str
    payload_kind: PayloadKind
    event_type: str
    semantic_rules: frozenset[str]
    config_versions: frozenset[str] = frozenset({"1.0.0"})


_CHANNELS = {
    "suricata.eve": SourceChannel(
        "eve_json",
        "suricata",
        "suricata.eve.flow",
        "structured",
        PayloadKind.JSON_OBJECT,
        "flow",
        frozenset({"suricata.flow"}),
    ),
    "openssh.auth": SourceChannel(
        "syslog_text",
        "openssh",
        "openssh.auth.accepted",
        "text",
        PayloadKind.TEXT,
        "ssh_login_accepted",
        frozenset({"openssh.accepted.publickey", "openssh.accepted.password"}),
        config_versions=frozenset({"1.0.0", "1.0.1"}),
    ),
    "ansible.facts": SourceChannel(
        "gathered_facts_json",
        "ansible",
        "ansible.facts.host",
        "structured",
        PayloadKind.JSON_OBJECT,
        "host_facts_snapshot",
        frozenset({"ansible.host-facts"}),
    ),
}


def approval_channel(
    *,
    source_type: str,
    producer: str,
    config: ParserConfigReference,
    implementation: ParserReference,
    semantic_rule: str,
) -> bool:
    return any(
        channel.source_type == source_type
        and channel.producer == producer
        and channel.config_id == config.config_id
        and config.version in channel.config_versions
        and _matches_implementation(channel, implementation)
        and semantic_rule in channel.semantic_rules
        for channel in _CHANNELS.values()
    )


def _matches_implementation(
    channel: SourceChannel, implementation: ParserReference
) -> bool:
    return (
        implementation.family == channel.family
        and implementation.implementation_id == f"{channel.family}.generic"
        and implementation.version == "1.0.0"
    )


def match_channel(record: ParsedRecord) -> SourceChannel | None:
    config = record.parser_config_reference
    payload = record.decoded.payload
    if (
        config is None
        or record.kind is not RecordKind.PHYSICAL_RECORD
        or record.adapted is not None
        or payload is None
    ):
        return None
    return next(
        (
            channel
            for channel in _CHANNELS.values()
            if config.config_id == channel.config_id
            and config.version in channel.config_versions
            and payload.kind is channel.payload_kind
            and record.mapping_source_type == channel.source_type
            and record.raw_record.source.producer_hint == channel.producer
            and _matches_implementation(channel, record.parser_reference)
        ),
        None,
    )


def event_type_for(record: ParsedRecord, channel: SourceChannel) -> str | None:
    evidence = record.evidence
    if (
        record.original_event_type == channel.event_type
        and evidence.original_event_type_rule in channel.semantic_rules
        and evidence.original_event_type_rule in evidence.matched_rules
        and evidence.field_refs
    ):
        return channel.event_type
    return None
