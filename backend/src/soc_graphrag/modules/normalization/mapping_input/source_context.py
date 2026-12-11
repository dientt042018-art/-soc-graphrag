from dataclasses import dataclass

from ..decoder.models import PayloadKind
from ..parsers.models import ParsedRecord, RecordKind

SOURCE_TYPE_POLICY = "soc.source-channel"
SOURCE_TYPE_POLICY_VERSION = "1.0.0"


@dataclass(frozen=True, slots=True)
class SourceChannel:
    source_type: str
    producer: str
    config_id: str
    family: str
    payload_kind: PayloadKind
    event_type: str
    semantic_rules: frozenset[str]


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


def match_channel(record: ParsedRecord) -> SourceChannel | None:
    profile = record.profile_reference
    config = record.parser_config_reference
    implementation = record.parser_reference
    channel = _CHANNELS.get(profile.profile_id)
    if (
        channel is None
        or profile.version != "1.1.0"
        or config is None
        or config.config_id != channel.config_id
        or config.version != "1.0.0"
        or implementation.family != channel.family
        or implementation.implementation_id != f"{channel.family}.generic"
        or implementation.version != "1.0.0"
        or record.adapted.parser_route.family != channel.family
        or record.adapted.parser_route.parser_config_id != config.config_id
        or record.adapted.payload_kind is not channel.payload_kind
        or record.adapted.payload_pointer != ""
        or record.kind is not RecordKind.PHYSICAL_RECORD
    ):
        return None
    return channel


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
