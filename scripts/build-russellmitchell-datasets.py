"""Extract and verify DS.02 datasets without changing original log bytes."""

import argparse
import hashlib
import json
import re
from collections import Counter, defaultdict
from contextlib import ExitStack
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory
from zipfile import ZipFile

PRIORITY = {
    "suricata/flow": "P0",
    "suricata/alert": "P0",
    "suricata/dns": "P1",
    "openssh/login_success": "P0",
    "linux_audit/user_auth": "P0",
    "linux_audit/user_acct": "P1",
    "linux_audit/user_start": "P1",
    "apache_access/http_request": "P0",
}
EXPECTED = dict(zip(PRIORITY, (413473, 10457, 194426, 66, 2566, 4474, 1915, 102705)))
ARCHIVE_SHA = "51a03f51daea0fbbdcfe9b8abe0dbbe10633716f4f98074f861204a162ee1978"
ROOT = Path(__file__).resolve().parents[1]
INTRANET = "gather/intranet_server/logs/"
WEB = INTRANET + "apache2/intranet.smith.russellmitchell.com-access.log.2"
EVE = INTRANET + "suricata/eve.json"
SSH = re.compile(
    rb"^([A-Z][a-z]{2} +\d+ \d\d:\d\d:\d\d) +(\S+) +sshd\[(\d+)\]: (Accepted \S+ for (\S+) from (\S+) port (\d+).*)$"
)
AUDIT = re.compile(
    rb"^type=(USER_AUTH|USER_ACCT|USER_START) msg=audit\(([\d.]+):(\d+)\):"
)
HTTP = re.compile(
    rb'^(?P<head>\S+(?: +\S+){2,3}) +\[(?P<t>[^\]]+)\] +"[A-Za-z!#$%&+.^_~-]+ \S+ HTTP/\d(?:\.\d)?" +\d{3} +(?:\d+|-)'
)
EVE_TYPES = re.compile(rb'"event_type"\s*:\s*"(flow|alert|dns)"')


def require(condition, message):
    if not condition:
        raise ValueError(message)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def locator(member, line):
    return f"{member}:{line}"


def dump_row(stream, row):
    stream.write(json.dumps(row, ensure_ascii=True, separators=(",", ":")) + "\n")


def dump_json(path, data):
    path.write_text(
        json.dumps(data, indent=2, ensure_ascii=True) + "\n", encoding="utf-8"
    )


def member_type(name):
    patterns = {
        "eve": r"gather/[^/]+/logs/suricata/eve\.json(?:\.\d+)?",
        "ssh": r"gather/[^/]+/logs/auth\.log(?:\.\d+)?",
        "audit": r"gather/[^/]+/logs/audit/audit\.log(?:\.\d+)?",
        "apache": r"gather/[^/]+/logs/apache2/[^/]*access[^/]*",
        "collector": r"gather/monitoring/logs/logstash/[^/]+/\d{4}-\d\d-\d\d-system\.auth\.log",
    }
    return next(
        (key for key, pattern in patterns.items() if re.fullmatch(pattern, name)), None
    )


def raw_timestamp(raw):
    return raw.decode("ascii")


def archive_records(archive, exclusions):
    """Yield canonical records in fixed source order and audit collector aliases."""
    direct = {}
    names = archive.namelist()
    require(len(set(names)) == len(names), "Archive contains duplicate member names")
    for member in sorted(
        names, key=lambda name: (member_type(name) == "collector", name)
    ):
        kind = member_type(member)
        if kind is None:
            continue
        parts = PurePosixPath(member).parts
        require(".." not in parts and "\\" not in member, "Unsafe member path")
        host = parts[4] if kind == "collector" else parts[1]
        host = (
            host.replace("-", "_")
            if kind == "collector" and host in ("intranet-server", "internal-share")
            else host
        )
        with archive.open(member) as stream:
            for line, raw in enumerate(stream, 1):
                reference = locator(member, line)
                if kind == "eve":
                    if not EVE_TYPES.search(raw):
                        continue
                    row = json.loads(raw)
                    group = "suricata/" + row["event_type"]
                    if group not in PRIORITY:
                        continue
                    time = row["timestamp"]
                    require(
                        datetime.fromisoformat(time).utcoffset() is not None, reference
                    )
                elif kind == "audit":
                    match = AUDIT.match(raw)
                    if not match:
                        continue
                    group = "linux_audit/" + raw_timestamp(match[1]).lower()
                    time = raw_timestamp(match[2])
                elif kind == "apache":
                    match = HTTP.match(raw)
                    if not match:
                        continue
                    group = "apache_access/http_request"
                    time = raw_timestamp(match["t"])
                    datetime.strptime(time, "%d/%b/%Y:%H:%M:%S %z")
                else:
                    envelope = json.loads(raw) if kind == "collector" else None
                    message = envelope["message"].encode("utf-8") if envelope else raw
                    match = SSH.fullmatch(message.rstrip(b"\r\n"))
                    if not match:
                        continue
                    group = "openssh/login_success"
                    time = raw_timestamp(match[1])
                    key = (b" ".join(match[1].split()), match[2], match[3], match[4])
                    if kind == "ssh":
                        direct.setdefault(key, []).append(reference)
                    elif key in direct and len(direct[key]) == 1:
                        exclusions.append(
                            {
                                "archive_member": member,
                                "archive_line": line,
                                "sha256": digest(raw),
                                "canonical_record_id": direct[key][0],
                                "collector_timestamp": envelope["@timestamp"],
                                "match": "syslog clock, hostname, PID, exact Accepted message",
                            }
                        )
                        continue
                timestamp_kind = {
                    "eve": "iso_with_offset",
                    "audit": "unix_seconds",
                    "apache": "apache_with_offset",
                    "ssh": "syslog_without_year_or_offset",
                    "collector": "syslog_without_year_or_offset",
                }[kind]
                # Keep the complete member path below the group/host and keep file suffixes.
                path = "/".join(("raw", group, host, *parts[2:]))
                row = {
                    "record_id": reference,
                    "archive_member": member,
                    "archive_line": line,
                    "host": host,
                    "source": group.split("/")[0],
                    "event_type": group.split("/")[1],
                    "priority": PRIORITY[group],
                    "format": kind,
                    "timestamp_raw": time,
                    "timestamp_kind": timestamp_kind,
                    "file": path,
                    "bytes": len(raw),
                    "sha256": digest(raw),
                    "ending": "CRLF"
                    if raw.endswith(b"\r\n")
                    else "LF"
                    if raw.endswith(b"\n")
                    else "none",
                }
                if kind == "eve":
                    row["sensor"] = host
                if kind == "collector":
                    row["collector_timestamp"] = envelope["@timestamp"]
                yield row, raw


def read_labels(archive):
    labels = {}
    for name in sorted(archive.namelist()):
        if not name.startswith("labels/") or name.endswith("/"):
            continue
        with archive.open(name) as stream:
            for sidecar_line, data in enumerate(stream, 1):
                entry = json.loads(data)
                reference = locator(
                    "gather/" + name.removeprefix("labels/"), entry["line"]
                )
                require(reference not in labels, "Duplicate original label reference")
                labels[reference] = {
                    "record_id": reference,
                    "sidecar": name,
                    "sidecar_line": sidecar_line,
                    "original": entry,
                }
    return labels


class Dataset:
    def __init__(self, path, stack, labels):
        self.path = path
        self.stack = stack
        self.labels = labels
        self.counts = defaultdict(Counter)
        self.files = {}
        self.bytes = Counter()
        self.lines = Counter()
        self.entities = Counter()
        for group in PRIORITY:
            (path / "raw" / group).mkdir(parents=True)
        (path / "ground_truth").mkdir()
        self.provenance = stack.enter_context(
            (path / "provenance.jsonl").open("w", encoding="utf-8", newline="\n")
        )
        self.ground_truth = stack.enter_context(
            (path / "ground_truth" / "labels.jsonl").open(
                "w", encoding="utf-8", newline="\n"
            )
        )
        self.label_count = 0

    def add(self, row, raw):
        path = row["file"]
        if path not in self.files:
            file = self.path / path
            file.parent.mkdir(parents=True, exist_ok=True)
            self.files[path] = self.stack.enter_context(file.open("xb"))
        target = self.files[path]
        require(
            not self.lines[path] or self.entities[path],
            f"Unterminated non-final record: {path}",
        )
        offset = self.bytes[path]
        self.bytes[path] += len(raw)
        self.lines[path] += 1
        self.entities[path] = raw.endswith(b"\n")
        target.write(raw)
        dump_row(
            self.provenance, dict(row, offset=offset, output_line=self.lines[path])
        )
        if row["record_id"] in self.labels:
            self.label_count += 1
            dump_row(self.ground_truth, self.labels[row["record_id"]])
        group = row["source"] + "/" + row["event_type"]
        for dimension, key in (
            ("group", group),
            ("source", row["source"]),
            ("priority", row["priority"]),
            ("host", row["host"]),
            ("host_group", row["host"] + "/" + group),
        ):
            self.counts[dimension, key].update(records=1, bytes=len(raw))

    def stats(self):
        grouped = defaultdict(dict)
        for (dimension, key), values in sorted(self.counts.items()):
            grouped[dimension][key] = dict(values)
        return {
            "records": sum(self.lines.values()),
            "raw_bytes": sum(self.bytes.values()),
            "ground_truth_records": self.label_count,
            "raw_files": len(self.files),
            "breakdown": dict(grouped),
        }


class DatasetReader:
    def __init__(self, path, stack, labels):
        self.path = path
        self.stack = stack
        self.labels = labels
        self.provenance = stack.enter_context(
            (path / "provenance.jsonl").open(encoding="utf-8")
        )
        self.ground = stack.enter_context(
            (path / "ground_truth" / "labels.jsonl").open(encoding="utf-8")
        )
        self.files = {}
        self.lines = Counter()

    def check(self, row, raw):
        path = row["file"]
        if path not in self.files:
            self.files[path] = self.stack.enter_context((self.path / path).open("rb"))
        stream = self.files[path]
        self.lines[path] += 1
        reference = row["record_id"]
        require(
            json.loads(next(self.provenance))
            == dict(row, offset=stream.tell(), output_line=self.lines[path]),
            f"Provenance mismatch: {reference}",
        )
        extracted = stream.readline()
        require(
            extracted == raw and digest(extracted) == row["sha256"],
            f"Raw mismatch: {reference}",
        )
        if reference in self.labels:
            require(
                json.loads(next(self.ground)) == self.labels[reference],
                f"Label mismatch: {reference}",
            )

    def finish(self):
        files = {
            file.relative_to(self.path).as_posix()
            for file in (self.path / "raw").rglob("*")
            if file.is_file()
        }
        require(files == self.files.keys(), "Unexpected/missing raw file")
        require(
            all(not stream.read(1) for stream in self.files.values()),
            "Extra raw records",
        )
        require(
            not self.provenance.read(1) and not self.ground.read(1),
            "Extra metadata or labels",
        )


def ref(member, line):
    return locator(member, line)


SSH_LINKS = [
    (INTRANET + "auth.log.1", 76, INTRANET + "audit/audit.log", 307, EVE, 12557),
    (INTRANET + "auth.log.1", 102, INTRANET + "audit/audit.log", 389, EVE, 14834),
    (INTRANET + "auth.log", 68, INTRANET + "audit/audit.log", 1577, EVE, 43456),
    (
        "gather/mail/logs/auth.log",
        67,
        "gather/mail/logs/audit/audit.log",
        5151,
        "gather/mail/logs/suricata/eve.json",
        16091,
    ),
    (
        "gather/mail/logs/auth.log.1",
        65,
        "gather/mail/logs/audit/audit.log",
        503,
        "gather/mail/logs/suricata/eve.json.1",
        22422,
    ),
    (
        "gather/mail/logs/auth.log.1",
        78,
        "gather/mail/logs/audit/audit.log",
        564,
        "gather/mail/logs/suricata/eve.json.1",
        23352,
    ),
]
WEB_LINKS = [(836, 51243), (5308, 51647), (8497, 51088)]
FIXED = (
    {ref(WEB, line) for line in (832, 836, 846, 5308, 8497, 8498, 8529)}
    | {
        ref(EVE, line)
        for line in (49564, 49567, 49571, 51243, 51191, 50869, 51647, 51088)
    }
    | {ref(INTRANET + "audit/audit.log", line) for line in (1860, 1861, 1863, 1866)}
    | {
        ref(member, line)
        for triple in SSH_LINKS
        for member, line in zip(triple[::2], triple[1::2])
    }
)


class DevelopmentSelection:
    def __init__(self, labels):
        self.labels = labels
        self.selected = {}
        self.buckets = Counter()
        self.flow_keys = set()
        self.relationships = []

    def consider(self, row, raw):
        group = row["source"] + "/" + row["event_type"]
        reference = row["record_id"]
        host = row["host"]
        time = row["timestamp_raw"]
        label = self.labels.get(reference)
        bucket, limit = None, 0
        if (
            reference in FIXED
            or group == "openssh/login_success"
            and row["format"] == "ssh"
        ):
            self.selected[reference] = (row, raw)
        elif group == "apache_access/http_request":
            if label:
                for tag in (
                    "service_scan",
                    "dirb",
                    "wpscan",
                    "webshell_upload",
                    "webshell_cmd",
                ):
                    if tag in label["original"]["labels"]:
                        bucket, limit = ("web_label", tag), 8
                        break
            elif host == "intranet_server" and time.startswith(
                ("23/Jan/2022:", "24/Jan/2022:03:5", "24/Jan/2022:04:0")
            ):
                # Preserve before/after context and spread closely spaced bursts.
                bucket, limit = ("web_control", time[:17]), 3
                if self.buckets["web_control"] >= 55:
                    limit = 0
        elif group.startswith("linux_audit"):
            result = "failure" if b"res=failed" in raw else "other"
            bucket, limit = (group, host, result), 3
        elif group == "suricata/dns" and host in ("intranet_server", "inet-firewall"):
            if time.startswith(
                ("2022-01-24T03:57:", "2022-01-24T04:37:", "2022-01-24T13:50:")
            ):
                bucket, limit = (group, host, time[:16]), 4
            elif time.startswith("2022-01-23T"):
                bucket, limit = (group, host, "comparison"), 5
        elif group == "suricata/flow" and host in ("intranet_server", "mail"):
            if time.startswith("2022-01-23T"):
                bucket, limit = (group, host, json.loads(raw)["proto"]), 4
        elif (
            group == "suricata/alert"
            and host in ("intranet_server", "cloud_share")
            and time.startswith(("2022-01-22T", "2022-01-23T"))
        ):
            bucket, limit = (group, host), 3
        if bucket is not None and self.buckets[bucket] < limit:
            self.buckets[bucket] += 1
            if bucket[0] == "web_control":
                self.buckets["web_control"] += 1
            self.selected[reference] = (row, raw)

    def prepare(self):
        require(
            not FIXED - self.selected.keys(), "DS.01 reference absent from extraction"
        )
        for row, raw in self.selected.values():
            if row["event_type"] in ("alert", "dns"):
                flow_id = json.loads(raw).get("flow_id")
                if flow_id is not None:
                    self.flow_keys.add((row["sensor"], flow_id))

    def include_flow(self, row, raw):
        if row["source"] == "suricata" and row["event_type"] == "flow":
            flow_id = json.loads(raw)["flow_id"]
            if (row["sensor"], flow_id) in self.flow_keys:
                self.selected[row["record_id"]] = (row, raw)

    def evidence(self):
        def iso(text):
            return datetime.fromisoformat(text).timestamp()

        def bounds(flow):
            return iso(flow["flow"]["start"]), iso(flow["flow"]["end"])

        def pair(kind, left, right):
            self.relationships.append({"kind": kind, "records": [left, right]})

        flows = defaultdict(list)
        for key, (row, raw) in self.selected.items():
            if row["event_type"] == "flow":
                j = json.loads(raw)
                flows[row["sensor"], j["flow_id"]].append((key, j))
        for key, (row, raw) in self.selected.items():
            if row["event_type"] not in ("alert", "dns"):
                continue
            j = json.loads(raw)
            for other, flow in flows[row["sensor"], j.get("flow_id")]:
                start, end = bounds(flow)

                def endpoints(item):
                    return {
                        (item["src_ip"], item.get("src_port")),
                        (item["dest_ip"], item.get("dest_port")),
                    }

                if (
                    start <= iso(j["timestamp"]) <= end
                    and endpoints(j) == endpoints(flow)
                    and j["proto"] == flow["proto"]
                ):
                    pair(
                        row["event_type"] + "_flow_same_sensor_id_interval_tuple",
                        key,
                        other,
                    )
        for (
            ssh_path,
            ssh_line,
            audit_path,
            audit_line,
            flow_path,
            flow_line,
        ) in SSH_LINKS:
            ssh, audit, flow = (
                ref(ssh_path, ssh_line),
                ref(audit_path, audit_line),
                ref(flow_path, flow_line),
            )
            ssh_row, ssh_bytes = self.selected[ssh]
            audit_row, audit_bytes = self.selected[audit]
            flow_row, flow_bytes = self.selected[flow]
            m = SSH.fullmatch(ssh_bytes.rstrip(b"\r\n"))
            fields = {
                name: quoted or bare
                for name, quoted, bare in re.findall(
                    rb"""(?:^|[ '\t])(pid|acct|addr)=(?:"([^"]*)"|([^\s'"]+))""",
                    audit_bytes,
                )
            }
            clock = (
                datetime.strptime(
                    "2022 " + ssh_row["timestamp_raw"], "%Y %b %d %H:%M:%S"
                )
                .replace(tzinfo=UTC)
                .timestamp()
            )
            require(
                audit_row["host"] == ssh_row["host"]
                and abs(float(audit_row["timestamp_raw"]) - clock) <= 2
                and fields == {b"pid": m[3], b"acct": m[5], b"addr": m[6]},
                f"SSH/Audit evidence changed: {ssh}",
            )
            pair("ssh_audit_same_host_pid_account_ip_within_2s", ssh, audit)
            j = json.loads(flow_bytes)
            start, end = bounds(j)
            require(
                flow_row["sensor"] == ssh_row["host"]
                and j["proto"] == "TCP"
                and (m[6].decode(), int(m[7]))
                in ((j["src_ip"], j["src_port"]), (j["dest_ip"], j["dest_port"]))
                and 22 in (j["src_port"], j["dest_port"])
                and start - 1 <= clock <= end + 1,
                f"SSH/Flow correlation changed: {ssh}",
            )
            pair("ssh_flow_tuple_time_candidate", ssh, flow)
        for web_line, flow_line in WEB_LINKS:
            web, flow = ref(WEB, web_line), ref(EVE, flow_line)
            row, raw = self.selected[web]
            j = json.loads(self.selected[flow][1])
            clock = datetime.strptime(
                row["timestamp_raw"], "%d/%b/%Y:%H:%M:%S %z"
            ).timestamp()
            start, end = bounds(j)
            require(
                HTTP.match(raw)["head"].split()[-3].decode() == j["src_ip"]
                and j["dest_ip"] == "10.143.2.4"
                and j["dest_port"] in (80, 443)
                and j["proto"] == "TCP"
                and start - 1 <= clock <= end + 1,
                f"Apache/Flow correlation changed: {web}",
            )
            pair("apache_flow_endpoint_time_candidate", web, flow)
        counts = Counter(x["kind"] for x in self.relationships)
        require(
            counts["dns_flow_same_sensor_id_interval_tuple"] > 0
            and counts["alert_flow_same_sensor_id_interval_tuple"] >= 3,
            "Missing EVE linked examples",
        )
        return dict(sorted(counts.items()))


def construct(archive_path, destination, scratch):
    with archive_path.open("rb") as stream:
        archive_hash = hashlib.file_digest(stream, "sha256").hexdigest()
    require(
        archive_hash == ARCHIVE_SHA, "Archive digest differs from the DS.01 snapshot"
    )
    research = scratch / "russellmitchell_research"
    development = scratch / "russellmitchell_development"
    with ZipFile(archive_path) as archive:
        labels = read_labels(archive)
        selection = DevelopmentSelection(labels)
        aliases = []
        with ExitStack() as stack:
            dataset = Dataset(research, stack, labels)
            for row, raw in archive_records(archive, aliases):
                dataset.add(row, raw)
                selection.consider(row, raw)
        research_stats = dataset.stats()
        require(
            {k: v["records"] for k, v in research_stats["breakdown"]["group"].items()}
            == EXPECTED,
            "DS.01 research counts do not match",
        )
        require(
            len(aliases) == 3 and research_stats["ground_truth_records"] == 7699,
            "Collector alias or retained label count differs from DS.01 expectation",
        )
        dump_json(research / "collector_aliases.json", aliases)
        print(
            "Research extract complete. Verifying all raw records against ZIP.",
            flush=True,
        )
        selection.prepare()
        verified_aliases = []
        with ExitStack() as stack:
            reader = DatasetReader(research, stack, labels)
            verified_labels = read_labels(archive)
            require(verified_labels == labels, "Archive label reread mismatch")
            for row, raw in archive_records(archive, verified_aliases):
                reader.check(row, raw)
                selection.include_flow(row, raw)
            reader.finish()
        require(
            json.loads((research / "collector_aliases.json").read_text())
            == verified_aliases,
            "Collector alias file does not match ZIP reread",
        )
        relations = selection.evidence()
        require(
            200 <= len(selection.selected) <= 400,
            "Development size outside requested range",
        )
        with ExitStack() as stack:
            dataset = Dataset(development, stack, labels)
            for key in sorted(selection.selected):
                dataset.add(*selection.selected[key])
        development_stats = dataset.stats()
        require(
            set(development_stats["breakdown"]["group"]) == PRIORITY.keys(),
            "Development must cover all eight groups",
        )
        require(
            0
            < development_stats["ground_truth_records"]
            < development_stats["records"],
            "Missing labeled or comparison records",
        )
        with ExitStack() as stack:
            reader = DatasetReader(development, stack, labels)
            for key in sorted(selection.selected):
                reader.check(*selection.selected[key])
            reader.finish()
        allowed_edges = set(selection.selected)
        require(
            all(set(x["records"]) <= allowed_edges for x in selection.relationships),
            "Relationship references outside Development",
        )
        dump_json(
            development / "ground_truth" / "relationships.json", selection.relationships
        )
    shared = {
        "schema_version": 1,
        "archive_sha256": archive_hash,
        "groups": PRIORITY,
        "record_boundary": "Original archive member line including original ending",
        "paths": "raw/<source>/<event_type>/<host>/<member suffix>",
        "identity": "archive member path + 1-based physical line",
        "timestamp_policy": "Original time text; syslog converted only transiently when checking DS.01 links",
    }
    for path, stats in ((research, research_stats), (development, development_stats)):
        dump_json(path / "manifest.json", dict(shared, dataset=path.name, counts=stats))
    report = {
        "status": "PASS",
        "archive": str(archive_path),
        "archive_bytes": archive_path.stat().st_size,
        "archive_sha256": archive_hash,
        "priority": PRIORITY,
        "baseline_ds01_counts": EXPECTED,
        "ds01_count_delta": {key: 0 for key in EXPECTED},
        "research": dict(research_stats, path=str(destination / research.name)),
        "development": dict(
            development_stats, path=str(destination / development.name)
        ),
        "collector_aliases_verified": len(aliases),
        "original_sidecar_records": len(labels),
        "relationships_verified": relations,
        "checks": dict.fromkeys(
            (
                "archive_digest",
                "group_host_counts",
                "all_raw_sha256",
                "archive_traceability",
                "timestamp_and_record_boundaries",
                "development_subset",
                "label_coordinates",
                "scope",
                "linked_evidence",
            ),
            "PASS",
        ),
    }
    return report, (research, development)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--archive", type=Path, default=Path(r"D:\CDM5\russellmitchell_no-pcaps.zip")
    )
    parser.add_argument("--destination", type=Path, default=Path(r"D:\SOC-Datasets"))
    parser.add_argument(
        "--verification", type=Path, default=ROOT / "docs/ds02_verification.json"
    )
    args = parser.parse_args()
    archive = args.archive.resolve(strict=True)
    destination = args.destination.resolve()
    verification = args.verification.resolve()
    require(
        not destination.is_relative_to(ROOT),
        "Dataset destination must be outside repository",
    )
    targets = [
        destination / name
        for name in ("russellmitchell_research", "russellmitchell_development")
    ]
    require(
        not any(
            path.exists() or path.is_symlink() for path in [*targets, verification]
        ),
        "Dataset or verification destination already exists",
    )
    destination.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".ds02-", dir=destination) as tmp:
        result, datasets = construct(archive, destination, Path(tmp))
        for dataset in datasets:
            dataset.rename(destination / dataset.name)
        with verification.open("x", encoding="utf-8") as stream:
            json.dump(result, stream, indent=2, ensure_ascii=True)
            stream.write("\n")
    print(
        json.dumps(
            {
                "status": result["status"],
                "research": result["research"]["records"],
                "development": result["development"]["records"],
            }
        ),
        flush=True,
    )


if __name__ == "__main__":
    main()
