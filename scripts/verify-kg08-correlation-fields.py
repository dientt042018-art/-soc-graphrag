"""Read-only correlation audit over FIX.05E using disposable SQLite."""

import argparse
import csv
import hashlib
import ipaddress
import json
import re
import runpy
from collections import Counter, defaultdict
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
FIX = ROOT / "scripts/verify-fix05e.py"
DS = ROOT / "scripts/build-russellmitchell-datasets.py"
RULES = (
    "alert_flow_same_sensor_id_interval_tuple",
    "dns_flow_same_sensor_id_interval_tuple",
    "ssh_audit_same_host_pid_account_ip_within_2s",
    "ssh_flow_tuple_time_candidate",
    "apache_flow_endpoint_time_candidate",
)


def capture(rows, dataset, ssh_pack):
    verifier = runpy.run_path(str(FIX))["run"]
    services = verifier.__globals__
    records = {row["record_id"]: {"row": row} for row in rows}
    active = None

    def observe(name, method, callback):
        original = services[name]
        parent = getattr(original, method)

        def call(self, *args, **kwargs):
            result = parent(self, *args, **kwargs)
            callback(args, result)
            return result

        services[name] = type(name, (original,), {method: call})

    def decode(args, result):
        nonlocal active
        raw = args[0]
        ordinal = int(raw.message_id.rsplit("-", 1)[1])
        active = records[rows[ordinal]["record_id"]]
        active["raw"] = raw
        active["decoded"] = result.status.value

    def parse(_, result):
        active["parsed"] = result.parsed_record

    def mapping(_, result):
        active["mapped"] = bool(result.execution and result.execution.committable)

    def build(_, result):
        active["candidate"] = result.candidate_event
        active["mapping"] = (
            result.mapping.execution.mapping_ref.mapping_id
            if result.candidate_event
            else None
        )

    def validate(_, result):
        active["validation_status"] = result.schema_validation_status.value
        active["technical_status"] = result.processing_status.value
        if result.decision and result.decision.toolkit_result.final:
            active["validated"] = json.loads(
                result.decision.toolkit_result.final.json_bytes
            )
            active["validated_digest"] = hashlib.sha256(
                result.decision.toolkit_result.final.json_bytes
            ).hexdigest()

    def persist(_, result):
        if result.event:
            active["stored"] = result.event

    def handoff(_, page):
        for item in page.items:
            records[item.event.processing_unit_id]["handoff"] = item

    observe("PayloadDecoder", "decode", decode)
    observe("ParserService", "parse", parse)
    observe("MappingService", "map", mapping)
    observe("EventBuilderService", "build", build)
    observe("ValidationService", "validate", validate)
    observe("NormalizedStorageService", "persist", persist)
    observe("NormalizedStorageService", "read_graph_events", handoff)
    try:
        with TemporaryDirectory(prefix="kg08-") as directory:
            verifier(
                SimpleNamespace(dataset=dataset, ssh_pack=ssh_pack),
                Path(directory) / "audit.sqlite3",
                None,
            )
    except AssertionError as exc:
        return records, str(exc)
    return records, None


def val(data, path):
    if not path:
        return None
    for part in path.split("."):
        if isinstance(data, list) and part.isdecimal():
            index = int(part)
            data = data[index] if index < len(data) else None
        elif isinstance(data, dict):
            data = data.get(part)
        else:
            return None
    return data


def milliseconds(text):
    delta = datetime.fromisoformat(text) - datetime(1970, 1, 1, tzinfo=UTC)
    return delta.days * 86400000 + delta.seconds * 1000 + delta.microseconds // 1000


def raw_fields(row, wire, clock, ds):
    source = row["source"]
    if source == "suricata":
        result = json.loads(wire)
        result["event_ms"] = milliseconds(result["timestamp"])
        return result
    text = wire.decode("utf-8")
    if source == "openssh":
        match = ds["SSH"].fullmatch(wire.rstrip(b"\r\n"))
        stamp, host, pid, _, user, address, port = [
            item.decode() for item in match.groups()
        ]
        clock_text = datetime.strptime(
            f"{clock.year} {stamp} {clock.utc_offset}", "%Y %b %d %H:%M:%S %z"
        ).isoformat()
        return {
            "timestamp_text": stamp,
            "hostname": host,
            "pid": pid,
            "user": user,
            "address": address,
            "port": port,
            "event_ms": milliseconds(clock_text),
        }
    if source == "linux_audit":
        header = re.match(r"type=(\w+) msg=audit\(([\d.]+):(\d+)\): (.*)", text)
        fields = {}
        for key, quoted, bare in re.findall(
            r"""(?:^|[ '\t])([A-Za-z_0-9]+)=(?:"([^"]*)"|([^\s'"]+))""", header[4]
        ):
            fields[key] = quoted or bare
        return dict(
            type=header[1],
            timestamp_text=header[2],
            serial=header[3],
            event_ms=int(Decimal(header[2]) * 1000),
            **fields,
        )
    match = ds["HTTP"].match(wire)
    head = match["head"].split()
    target = re.search(rb' "[^ ]+ ([^ ]+) HTTP/', wire)[1].decode()
    stamp = match["t"].decode()
    return {
        "remote_addr": head[-3].decode(),
        "vhost": head[0].decode() if len(head) == 4 else None,
        "request_target": target,
        "timestamp_text": stamp,
        "event_ms": milliseconds(
            datetime.strptime(stamp, "%d/%b/%Y:%H:%M:%S %z").isoformat()
        ),
    }


def identity(value):
    return value


def ip(value):
    return str(ipaddress.ip_address(value))


def protocol(value):
    return {"TCP": 6, "UDP": 17, "IPv6-ICMP": 58, "ICMP": 1}[value]


def dns_answers(entries, key):
    return [item[key] for item in entries if key in item]


def specs(source, kind):
    # Each spec declares the source token, parsed path, output path and expected conversion.
    time_path = "timestamp" if source == "suricata" else "timestamp_text"
    fields = [
        ("event time", "event_ms", time_path, "time", identity),
        ("raw timestamp / precision", time_path, time_path, "", identity),
    ]
    if source == "suricata":
        evidence = "evidences.0." if kind == "alert" else ""
        fields += [
            ("native flow ID", "flow_id", "flow_id", "unmapped.suricata_flow_id", str),
            ("record type", "event_type", "event_type", "", identity),
            ("source IP", "src_ip", "src_ip", evidence + "src_endpoint.ip", ip),
            ("destination IP", "dest_ip", "dest_ip", evidence + "dst_endpoint.ip", ip),
            (
                "source port",
                "src_port",
                "src_port",
                evidence + "src_endpoint.port",
                int,
            ),
            (
                "destination port",
                "dest_port",
                "dest_port",
                evidence + "dst_endpoint.port",
                int,
            ),
            (
                "protocol",
                "proto",
                "proto",
                "unmapped.suricata_proto"
                if evidence
                else "connection_info.protocol_num",
                identity if evidence else protocol,
            ),
        ]
        if kind == "flow":
            fields += [
                ("start time", "flow.start", "flow.start", "start_time", milliseconds),
                ("end time", "flow.end", "flow.end", "end_time", milliseconds),
            ]
        if kind == "alert":
            fields.append(
                (
                    "finding signature",
                    "alert.signature_id",
                    "alert.signature_id",
                    "finding_info.analytic.uid",
                    str,
                )
            )
        if kind == "dns":
            fields += [
                ("DNS query", "dns.rrname", "dns.rrname", "query.hostname", identity),
                ("DNS record type", "dns.rrtype", "dns.rrtype", "query.type", identity),
                ("DNS return code text", "dns.rcode", "dns.rcode", "rcode", identity),
                (
                    "DNS return code ID",
                    "dns.rcode",
                    "dns.rcode",
                    "rcode_id",
                    lambda value: {"NOERROR": 0, "NXDOMAIN": 3}[value],
                ),
                (
                    "DNS message kind",
                    "dns.type",
                    "dns.type",
                    "activity_id",
                    lambda value: {"query": 1, "answer": 2}[value],
                ),
                (
                    "DNS answers",
                    "dns.answers",
                    "dns.answers",
                    "answers",
                    lambda value: dns_answers(value, "rdata"),
                ),
                (
                    "DNS answer TTL",
                    "dns.answers",
                    "dns.answers",
                    "answers",
                    lambda value: dns_answers(value, "ttl"),
                ),
                (
                    "DNS answer type",
                    "dns.answers",
                    "dns.answers",
                    "answers",
                    lambda value: dns_answers(value, "type"),
                ),
            ]
    elif source == "openssh":
        fields += [
            (
                "host",
                "hostname",
                "hostname",
                "unmapped.openssh_observed_hostname",
                identity,
            ),
            ("PID", "pid", "pid", "unmapped.openssh_sshd_pid", int),
            ("account", "user", "user", "user.name", identity),
            ("source IP", "address", "address", "src_endpoint.ip", ip),
            ("source port", "port", "port", "src_endpoint.port", int),
        ]
    elif source == "linux_audit":
        fields += [
            ("record type", "type", "type", "unmapped.audit_type", identity),
            ("PID", "pid", "pid", "actor.process.pid", int),
            ("account", "acct", "message.acct", "user.name", identity),
            ("session UID", "ses", "ses", "session.uid", identity),
            ("source IP", "addr", "message.addr", "src_endpoint.ip", ip),
            (
                "host field",
                "hostname",
                "message.hostname",
                "unmapped.audit_hostname",
                identity,
            ),
            ("audit serial", "serial", "serial", "unmapped.audit_serial", identity),
            (
                "audit operation",
                "op",
                "message.op",
                "unmapped.audit_operation",
                identity,
            ),
        ]
    else:
        fields += [
            ("source IP", "remote_addr", "remote_addr", "src_endpoint.ip", ip),
            (
                "HTTP request target",
                "request_target",
                "request_target",
                "unmapped.apache_request_target",
                identity,
            ),
            ("HTTP vhost", "vhost", "vhost", "unmapped.apache_vhost", identity),
        ]
    return fields


def group(row):
    return f"{row['source']}/{row['event_type']}"


def usable(value):
    return value is not None and value not in (
        "",
        "-",
        "?",
        "4294967295",
        "unset",
        [],
        {},
    )


def event_payload(item):
    return json.loads(item.event.payload_json) if item else None


def field_matrix(records):
    tally = defaultdict(Counter)
    for entry in records.values():
        row, raw = entry["row"], entry["oracle"]
        group_name = group(row)
        source, kind = row["source"], row["event_type"]
        parsed = entry.get("parsed")
        handoff = entry.get("handoff")
        archived = entry.get("raw")
        event = event_payload(handoff)
        stored = entry.get("stored")
        documents = (
            entry.get("candidate"),
            entry.get("validated"),
            json.loads(stored.payload_json) if stored else None,
            event,
        )
        for name, raw_path, parsed_path, target, transform in specs(source, kind):
            key = (group(row), name, raw_path, parsed_path, target)
            c = tally[key]
            c["records"] += 1
            value = val(raw, raw_path)
            if name in ("DNS answers", "DNS answer TTL", "DNS answer type") and usable(
                value
            ):
                key_name = {
                    "DNS answers": "rdata",
                    "DNS answer TTL": "ttl",
                    "DNS answer type": "rrtype",
                }[name]
                if not dns_answers(value, key_name):
                    value = None
            if not usable(value):
                c["SOURCE_ABSENT"] += 1
                continue
            c["raw_present"] += 1
            parsed_value = val(parsed.data, parsed_path) if parsed else None
            parsed_expected = val(raw, parsed_path) if name == "event time" else value
            if name == "event time" and source == "linux_audit":
                parsed_expected = raw["timestamp_text"]
            if name in ("source port", "PID") and source == "openssh":
                parsed_expected = int(value)
            parsed_missing = not usable(parsed_value)
            c["parsed_present"] += not parsed_missing
            if parsed_missing or (
                usable(parsed_expected) and parsed_value != parsed_expected
            ):
                c["first:Parser"] += 1
                c["RAW_ONLY" if parsed_missing else "INCORRECT"] += 1
                continue
            if not target:
                c["first:Mapping"] += 1
                c["RAW_ONLY"] += 1
                continue
            if name in ("DNS answers", "DNS answer TTL", "DNS answer type"):
                output_key = {
                    "DNS answers": "rdata",
                    "DNS answer TTL": "ttl",
                    "DNS answer type": "type",
                }[name]
                expected_key = "rrtype" if name == "DNS answer type" else output_key
                expected = dns_answers(value, expected_key)
                observed = [
                    dns_answers(val(doc, target) or [], output_key) for doc in documents
                ]
            else:
                try:
                    expected = transform(value)
                except (ValueError, KeyError):
                    c["UNVERIFIED"] += 1
                    continue
                observed = [val(doc, target) for doc in documents]
            for stage, found in zip(
                ("candidate", "validated", "stored", "handoff"), observed, strict=True
            ):
                c[f"{stage}_present"] += usable(found)
            for index, (stage, found) in enumerate(
                zip(
                    ("Mapping", "Validation", "Storage", "Handoff"),
                    observed,
                    strict=True,
                )
            ):
                if documents[index] is None:
                    c["UNVERIFIED"] += 1
                    c[f"first:{stage}"] += 1
                    break
                if found != expected or type(found) is not type(expected):
                    c["LOST" if not usable(found) else "INCORRECT"] += 1
                    c[f"first:{stage}"] += 1
                    break
            else:
                c[
                    "TRANSFORMED"
                    if transform is not identity or name == "event time"
                    else "PRESERVED"
                ] += 1

        def metadata(
            name,
            raw_path,
            target,
            present,
            good,
            status,
            stage="",
            group_name=group_name,
        ):
            c = tally[(group_name, name, raw_path, "", target)]
            c["records"] += 1
            c["raw_present"] += present
            c["handoff_present"] += good
            c[status] += 1
            if stage:
                c[f"first:{stage}"] += 1

        metadata(
            "archive provenance",
            "provenance.record_id + raw SHA-256",
            "event.processing_unit_id + raw_references[].reference_json",
            True,
            bool(
                handoff
                and archived
                and handoff.event.processing_unit_id == row["record_id"]
                and len(handoff.raw_references) == 1
                and handoff.raw_references[0].raw_record_id == archived.raw_record_id
                and json.loads(handoff.raw_references[0].reference_json)["sha256"]
                == row["sha256"]
            ),
            (
                "PRESERVED"
                if handoff
                and archived
                and handoff.event.processing_unit_id == row["record_id"]
                and len(handoff.raw_references) == 1
                and handoff.raw_references[0].raw_record_id == archived.raw_record_id
                and json.loads(handoff.raw_references[0].reference_json)["sha256"]
                == row["sha256"]
                else "INCORRECT"
                if handoff
                else "UNVERIFIED"
            ),
        )
        metadata(
            "environment scope",
            "RawRecord.source.environment_id",
            "event.environment_id",
            bool(archived),
            bool(
                handoff
                and archived
                and handoff.event.environment_id == archived.source.environment_id
            ),
            "METADATA_ONLY" if handoff else "UNVERIFIED",
        )
        metadata(
            "source identity",
            "RawRecord.source.source_id",
            "event.source_id",
            bool(archived),
            bool(
                handoff
                and archived
                and handoff.event.source_id == archived.source.source_id
            ),
            "METADATA_ONLY" if handoff else "UNVERIFIED",
        )
        metadata(
            "source record type declaration",
            "RawRecord.log_type_hint",
            "event.mapping_ref.mapping_id",
            bool(archived),
            bool(
                handoff
                and parsed
                and parsed.original_event_type == archived.log_type_hint
            ),
            "METADATA_ONLY" if handoff else "UNVERIFIED",
        )
        metadata(
            "time kind",
            "provenance.timestamp_kind",
            "",
            True,
            False,
            "METADATA_ONLY",
            "Ingestion",
        )
        metadata(
            "network scope",
            "RawRecord.source.source_config (empty fixture)",
            "",
            False,
            False,
            "SOURCE_ABSENT",
            "Source Registry",
        )
        if source == "suricata":
            metadata(
                "verified sensor identity",
                "provenance.sensor",
                "",
                bool(row.get("sensor")),
                False,
                "METADATA_ONLY",
                "Ingestion",
            )
        if source in ("openssh", "linux_audit"):
            metadata(
                "account namespace",
                "no namespace in payload or fixture",
                "",
                False,
                False,
                "SOURCE_ABSENT",
                "Source Registry",
            )
        if source in ("openssh", "linux_audit", "apache_access"):
            metadata(
                "authoritative emitting host / observer",
                "provenance.host",
                "",
                bool(row.get("host")),
                False,
                "METADATA_ONLY",
                "Ingestion",
            )
            metadata(
                "destination server identity/IP",
                "no authoritative destination in payload or fixture",
                "",
                False,
                False,
                "SOURCE_ABSENT",
                "Source Registry",
            )
            metadata(
                "destination port",
                "no destination listener in payload",
                "",
                False,
                False,
                "SOURCE_ABSENT",
            )
        if source == "openssh":
            metadata(
                "Time Context",
                "RawRecord.time_context",
                "",
                bool(archived and archived.time_context),
                False,
                "RAW_ONLY" if archived and archived.time_context else "SOURCE_ABSENT",
                "Mapping",
            )
            metadata(
                "session UID",
                "no session UID in syslog",
                "",
                False,
                False,
                "SOURCE_ABSENT",
            )
        else:
            metadata(
                "Time Context",
                "native time carries offset or epoch",
                "",
                False,
                False,
                "NOT_APPLICABLE",
            )
        if source in ("linux_audit", "apache_access"):
            metadata(
                "source port",
                "no client port in selected raw format",
                "",
                False,
                False,
                "SOURCE_ABSENT",
            )
        if kind == "alert":
            has_occurrence = bool(val(event, "evidences.0"))
            metadata(
                "finding occurrence",
                "EVE alert + source/destination tuple",
                "payload_json.evidences[0]",
                True,
                has_occurrence,
                "TRANSFORMED" if has_occurrence else "UNVERIFIED",
            )
            metadata(
                "stable occurrence index",
                "no native occurrence index",
                "evidences array index only",
                False,
                has_occurrence,
                "METADATA_ONLY" if has_occurrence else "UNVERIFIED",
            )
            has_uid = bool(val(event, "finding_info.uid"))
            metadata(
                "generated finding UID",
                "raw identity and finding mapping",
                "payload_json.finding_info.uid",
                True,
                has_uid,
                "TRANSFORMED" if has_uid else "UNVERIFIED",
            )
    return tally


def write_matrix(path, tally):
    columns = (
        "records",
        "raw_present",
        "parsed_present",
        "candidate_present",
        "validated_present",
        "stored_present",
        "handoff_present",
        "PRESERVED",
        "TRANSFORMED",
        "METADATA_ONLY",
        "RAW_ONLY",
        "LOST",
        "INCORRECT",
        "SOURCE_ABSENT",
        "NOT_APPLICABLE",
        "UNVERIFIED",
    )
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(
            (
                "group",
                "field",
                "raw_path",
                "parsed_path",
                "candidate_validated_path",
                "stored_handoff_path",
                "mapping_config",
                *columns,
                "first_gap_stage_counts",
            )
        )
        mappings = {
            "openssh/login_success": "linux_auth/ssh_login_accepted.yaml",
        }
        for (name, field, raw, parsed, target), counts in sorted(tally.items()):
            stages = {
                key.removeprefix("first:"): value
                for key, value in counts.items()
                if key.startswith("first:")
            }
            config = mappings.get(name, name + ".yaml")
            # Paths under the payload are the same after validation and storage.
            downstream = (
                (
                    target
                    if target.startswith(("event.", "evidences array", "payload_json."))
                    else "event.payload_json:" + target
                )
                if target
                else ""
            )
            candidate = (
                ""
                if target.startswith(("event.", "evidences array", "payload_json."))
                else target
            )
            writer.writerow(
                (
                    name,
                    field,
                    raw,
                    parsed,
                    candidate,
                    downstream,
                    config,
                    *(counts[col] for col in columns),
                    json.dumps(stages, sort_keys=True),
                )
            )


def handoff_fields(item):
    """Project correlation inputs from the public handoff only."""
    j = event_payload(item)
    event = item.event
    a = val(j, "evidences.0") if event.class_uid == 2004 else j
    source = val(a, "src_endpoint") or {}
    destination = val(a, "dst_endpoint") or {}
    proto = val(j, "connection_info.protocol_num")
    if proto is None and val(j, "unmapped.suricata_proto"):
        proto = protocol(val(j, "unmapped.suricata_proto"))
    return {
        "env": str(event.environment_id),
        "source": str(event.source_id),
        "sensor": val(j, "unmapped.sensor_id"),
        "host": val(j, "unmapped.authoritative_host_id"),
        "observed_hostname": val(j, "unmapped.openssh_observed_hostname"),
        "namespace": val(j, "unmapped.account_namespace"),
        "network": val(j, "connection_info.network_scope_id"),
        "flow": val(j, "unmapped.suricata_flow_id"),
        "proto": proto,
        "src": source.get("ip"),
        "sp": source.get("port"),
        "dst": destination.get("ip"),
        "dp": destination.get("port"),
        "account": val(j, "user.name"),
        "pid": val(j, "actor.process.pid") or val(j, "unmapped.openssh_sshd_pid"),
        "time": event.event_time,
        "start": val(j, "start_time"),
        "end": val(j, "end_time"),
        "mapping": event.mapping_ref.mapping_id,
    }


def compare(rule, left, right):
    """None marks a pair that cannot be evaluated with the supplied fields."""
    if left["env"] != right["env"]:
        return False
    if rule in (0, 1):
        fields = ("sensor", "flow", "src", "dst", "sp", "dp", "proto")
        if any(left.get(k) is None or right.get(k) is None for k in fields):
            return None
        if any(left[k] != right[k] for k in ("sensor", "flow", "proto")):
            return False
        first = {(left["src"], left["sp"]), (left["dst"], left["dp"])}
        second = {(right["src"], right["sp"]), (right["dst"], right["dp"])}
        if first != second:
            return False
    elif rule == 2:
        fields = ("host", "namespace", "pid", "account", "src", "time")
        if any(left.get(k) is None or right.get(k) is None for k in fields):
            return None
        return (
            all(left[k] == right[k] for k in fields[:-1])
            and abs(left["time"] - right["time"]) <= 2000
        )
    else:
        if not left.get("network") or not right.get("network"):
            return None
        if left["network"] != right["network"]:
            return False
        keys = ("src", "dst", "dp", "proto")
        if rule == 3:
            keys += ("sp",)
        if any(left.get(k) is None or right.get(k) is None for k in keys):
            return None
        if any(left[k] != right[k] for k in keys):
            return False
    if (
        left.get("time") is None
        or right.get("start") is None
        or right.get("end") is None
    ):
        return None
    tolerance = 1000 if rule in (3, 4) else 0
    return right["start"] - tolerance <= left["time"] <= right["end"] + tolerance


def compare_pairs(items, references):
    prefixes = (
        ("suricata.alert", "suricata.flow"),
        ("suricata.dns", "suricata.flow"),
        ("linux_auth.ssh_login_accepted", "linux_audit."),
        ("linux_auth.ssh_login_accepted", "suricata.flow"),
        ("apache_access.http_request", "suricata.flow"),
    )
    out = {}
    for i, (source, target) in enumerate(prefixes):
        left = {
            key: value
            for key, value in items.items()
            if value["mapping"].startswith(source)
        }
        right = {
            key: value
            for key, value in items.items()
            if value["mapping"].startswith(target)
        }
        confirmed, dismissed, unknown, conditional = set(), set(), set(), set()
        for left_key, a in left.items():
            for right_key, b in right.items():
                pair = (left_key, right_key)
                result = compare(i, a, b)
                (
                    confirmed
                    if result is True
                    else dismissed
                    if result is False
                    else unknown
                ).add(pair)
                # This is only the partition created by FIX.05E, never a production assertion.
                if (
                    i in (0, 1)
                    and a["source"] == b["source"]
                    and compare(
                        i, dict(a, sensor=a["source"]), dict(b, sensor=b["source"])
                    )
                    is True
                ):
                    conditional.add(pair)
        expected = references[RULES[i]]
        missing = expected - confirmed - dismissed - unknown
        unseen = (expected & unknown) | missing
        further = confirmed - expected
        status = (
            "BLOCKED"
            if not confirmed and unseen
            else "PARTIAL"
            if unseen or further or dismissed & expected
            else "PASS"
        )
        out[f"EC.0{i + 1}"] = {
            "status": status,
            "reference": len(expected),
            "recovered": sorted(expected & confirmed),
            "missed": sorted(expected & dismissed),
            "additional": sorted(further),
            "unverifiable": sorted(unseen),
            "fixture_source_partition_only": {
                "reference_matches": sorted(expected & conditional),
                "additional": sorted(conditional - expected),
            },
        }
    return out


def controls():
    left = {
        "env": "synthetic-env",
        "source": "fixture-source",
        "sensor": "sensor-a",
        "host": "host-a",
        "namespace": "accounts-a",
        "network": "network-a",
        "flow": "123",
        "proto": 6,
        "src": "192.0.2.1",
        "dst": "192.0.2.2",
        "sp": 1234,
        "dp": 22,
        "pid": 345,
        "account": "sample",
        "time": 10020,
        "start": 10000,
        "end": 10100,
    }
    checks = {
        "different_sensor": compare(0, left, dict(left, sensor="sensor-b")) is False,
        "different_host": compare(2, left, dict(left, host="host-b")) is False,
        "different_namespace": compare(2, left, dict(left, namespace="accounts-b"))
        is False,
        "outside_window": compare(2, left, dict(left, time=13000)) is False,
        "missing_scope": compare(3, dict(left, network=None), left) is None,
        "different_environment": compare(1, left, dict(left, env="other")) is False,
        "multiple_flow_candidates_retained": sum(
            compare(4, left, candidate) is True
            for candidate in (left, dict(left, start=9950, end=10150))
        )
        == 2,
        "matching_tuple": compare(0, left, left) is True,
    }
    return {"synthetic": True, "checks": checks}


def oracle(dataset, records, ds):
    selection = ds["DevelopmentSelection"]({})
    for key, entry in records.items():
        row = entry["row"]
        raw = entry.get("raw")
        root = dataset.resolve()
        path = (root / row["file"]).resolve()
        if not path.is_relative_to(root):
            raise ValueError("Dataset path escapes root")
        with path.open("rb") as stream:
            stream.seek(row["offset"])
            wire = stream.read(row["bytes"])
        if hashlib.sha256(wire).hexdigest() != row["sha256"]:
            raise ValueError(f"DS.02 raw digest mismatch for {key}")
        clock = raw.time_context if raw else None
        if row["source"] == "openssh" and clock is None:
            raise ValueError(f"Missing verified clock for {key}")
        entry["oracle"] = raw_fields(row, wire, clock, ds)
        selection.selected[key] = (row, wire)
    # DS.02 enumerates sensor/ID/tuple pairs and revalidates the pinned EC.03–05
    # witness pairs against raw headers, endpoints and intervals.
    selection.evidence()
    references = {rule: set() for rule in RULES}
    for item in selection.relationships:
        references[item["kind"]].add(tuple(item["records"]))
    documented = defaultdict(set)
    for item in json.loads((dataset / "ground_truth/relationships.json").read_bytes()):
        documented[item["kind"]].add(tuple(item["records"]))
    if references != documented:
        raise ValueError(
            "Independent raw check disagrees with DS.02 reference identities"
        )
    return references


def summary(records):
    stages = defaultdict(Counter)
    warnings = Counter()
    warning_records = []
    precision = defaultdict(Counter)
    flow_id = Counter()
    for key, entry in records.items():
        row = entry["row"]
        c = stages[group(row)]
        c["expected"] += 1
        for stage in (
            "raw",
            "decoded",
            "parsed",
            "candidate",
            "validated",
            "stored",
            "handoff",
        ):
            c[stage] += entry.get(stage) is not None
        c["mapped"] += entry.get("mapped", False)
        oracle_row = entry["oracle"]
        stamp = oracle_row.get("timestamp", oracle_row.get("timestamp_text"))
        fraction = re.search(r"\.([0-9]+)", stamp)
        significant = len(fraction[1].rstrip("0")) if fraction else 0
        precision[group(row)][f"{significant}_fractional_digits"] += 1
        if row["source"] == "suricata":
            fid = oracle_row["flow_id"]
            flow_id["raw_ids"] += 1
            flow_id["over_js_safe_integer"] += fid > 2**53 - 1
            observed = val(
                event_payload(entry.get("handoff")), "unmapped.suricata_flow_id"
            )
            flow_id["exact_decimal_string"] += type(
                observed
            ) is str and observed == str(fid)
        if entry.get("validation_status"):
            c[entry["validation_status"]] += 1
        if entry.get("technical_status"):
            c[entry["technical_status"]] += 1
        if entry.get("stored"):
            stored = entry["stored"]
            handoff = entry.get("handoff")
            c["validated_storage_bytes_match"] += (
                stored.payload_sha256 == entry["validated_digest"]
            )
            c["storage_handoff_match"] += bool(handoff and handoff.event == stored)
            c["candidate_validated_object_match"] += entry.get(
                "candidate"
            ) == entry.get("validated")
        if (
            row["event_type"] == "dns"
            and entry.get("validation_status") == "VALID_WITH_WARNINGS"
        ):
            stored = entry.get("stored")
            if stored:
                report = json.loads(stored.validation_report)
                for finding in val(report, "validation.findings") or []:
                    warnings[
                        (
                            finding.get("code"),
                            finding.get("path"),
                            finding.get("message"),
                        )
                    ] += 1
            warning_records.append(key)
    return {
        "stages": stages,
        "time_precision": precision,
        "flow_id_integrity": flow_id,
        "dns_warning_records": warning_records,
        "dns_warning_findings": [
            {"code": code, "path": path, "message": message, "count": count}
            for (code, path, message), count in warnings.items()
        ],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", required=True, type=Path)
    parser.add_argument("--ssh-pack", required=True, type=Path)
    parser.add_argument("--out", type=Path, default=ROOT / "docs")
    args = parser.parse_args()
    rows = [
        json.loads(line)
        for line in (args.dataset / "provenance.jsonl").read_bytes().splitlines()
    ]
    if len(rows) != len({row["record_id"] for row in rows}) or len(rows) != 266:
        raise ValueError("Expected 266 distinct Development records")
    records, verifier_failure = capture(rows, args.dataset, args.ssh_pack)
    refs = oracle(args.dataset, records, runpy.run_path(str(DS)))
    items = {
        key: handoff_fields(entry["handoff"])
        for key, entry in records.items()
        if entry.get("handoff")
    }
    results = summary(records)
    controls_result = controls()
    warning_ids = set(results["dns_warning_records"])
    results["dns_warning_reference_pairs"] = sorted(
        pair for pair in refs[RULES[1]] if pair[0] in warning_ids
    )
    results.update(
        fixture_verifier_failure=verifier_failure,
        correlation=compare_pairs(items, refs),
        reference_identities={
            f"EC.0{index + 1}": sorted(refs[rule]) for index, rule in enumerate(RULES)
        },
        negative_controls=controls_result,
        scope_coverage={
            name: sum(bool(item[name]) for item in items.values())
            for name in ("env", "source", "sensor", "host", "namespace", "network")
        },
        scope_provenance="FIX.05E provisions a fixture DataSource for each dataset producer/host, with empty source_config",
        normalized_handoff_rows=len(items),
        status="PARTIAL"
        if len(items) == 266 and verifier_failure is None
        else "BLOCKED",
    )
    if not all(controls_result["checks"].values()):
        results["status"] = "FAIL"
    write_matrix(args.out / "kg08_correlation_field_matrix.csv", field_matrix(records))
    (args.out / "kg08_correlation_verification.json").write_text(
        json.dumps(results, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    print("KG.08", results["status"], "handoff", len(items))


if __name__ == "__main__":
    main()
