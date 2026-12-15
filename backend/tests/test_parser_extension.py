from pathlib import Path

import pytest
from test_payload_decoder import raw_record

from soc_graphrag.modules.normalization.decoder.service import PayloadDecoder
from soc_graphrag.modules.normalization.parsers import (
    ParserConfigRegistry,
    ParserRegistry,
    ParserService,
)
from soc_graphrag.modules.normalization.parsers.models import (
    ParseErrorCode,
    ParseStatus,
)
from soc_graphrag.modules.normalization.source_adapter import SourceAdapterService
from soc_graphrag.modules.normalization.source_adapter.registry import ProfileRegistry

ROOT = Path(__file__).resolve().parents[2]
AUDIT_HEADER = b"type=USER_AUTH msg=audit(1642999060.603:2226): "


@pytest.fixture(scope="module")
def parser():
    service = ParserService(
        ParserRegistry.defaults(),
        ParserConfigRegistry.from_directory(ROOT / "resources/parser_configs"),
    )
    assert service.preflight() == ()
    return service


def parse(parser, wire, producer="linux_audit", hint="user_auth"):
    raw = raw_record(wire, "text/plain")
    raw = raw.model_copy(
        update={
            "source": raw.source.model_copy(update={"producer_hint": producer}),
            "log_type_hint": hint,
        }
    )
    decoded = PayloadDecoder().decode(raw)
    return parser.parse(SourceAdapterService(ProfileRegistry()).adapt(decoded))


def test_audit_preserves_quoted_and_nested_values(parser):
    wire = AUDIT_HEADER + (
        b'pid=0012 uid=33 auid=4294967295 ses=4294967295 note="outer words" '
        b"""msg='op=PAM:authentication acct="quoted \\"label\\"" exe="/usr/bin/su" addr=? res=success'\r\n"""
    )
    result = parse(parser, wire)
    assert result.status is ParseStatus.PARSED
    record = result.parsed_record
    assert record.raw_record.raw_payload == wire
    assert record.original_event_type == "user_auth"
    assert record.evidence.original_event_type_rule == "linux.audit.pam"
    assert record.data == {
        "type": "USER_AUTH",
        "timestamp_text": "1642999060.603",
        "serial": "2226",
        "pid": "0012",
        "uid": "33",
        "auid": "4294967295",
        "ses": "4294967295",
        "note": "outer words",
        "message": {
            "op": "PAM:authentication",
            "acct": r"quoted \"label\"",
            "exe": "/usr/bin/su",
            "addr": "?",
            "res": "success",
        },
    }


@pytest.mark.parametrize(
    "body",
    [
        b"pid=1 pid=2 msg='acct=fixture'",
        b"pid=1 msg='acct=one acct=two'",
        b"pid=1 msg='acct=fixture",
        b"pid=1",
        b"pid=1 msg=''",
        b"pid=1 msg='acct=fixture' timestamp_text=forged",
        b"pid=1 msg='acct=fixture'\nsecond=record",
        b'pid=1 msg="acct=fixture"attached=x',
    ],
)
def test_audit_rejects_malformed_records_without_partial_output(parser, body):
    result = parse(parser, AUDIT_HEADER + body)
    assert result.status is ParseStatus.REJECTED
    assert result.error_code is ParseErrorCode.INVALID_RECORD_STRUCTURE
    assert result.parsed_record is None


def test_audit_rejects_malformed_epoch_and_unconfigured_header(parser):
    invalid = parse(
        parser,
        AUDIT_HEADER.replace(b"1642999060.603", b"1642999060..603")
        + b"msg='acct=fixture'",
    )
    unsupported = parse(
        parser, AUDIT_HEADER.replace(b"USER_AUTH", b"USER_END") + b"msg='acct=fixture'"
    )
    assert invalid.error_code is ParseErrorCode.INVALID_RECORD_STRUCTURE
    assert unsupported.error_code is ParseErrorCode.UNSUPPORTED_RECORD_TYPE
    assert invalid.parsed_record is unsupported.parsed_record is None


def test_audit_rejects_supported_header_declared_as_different_route(parser):
    result = parse(
        parser,
        AUDIT_HEADER.replace(b"USER_AUTH", b"USER_ACCT")
        + b"pid=1 msg='acct=fixture res=success'",
    )
    assert result.status is ParseStatus.REJECTED
    assert result.error_code is ParseErrorCode.UNSUPPORTED_RECORD_TYPE
    assert result.parsed_record is None


def test_apache_vhost_combined_preserves_quoted_field_escapes(parser):
    raw = (
        rb'fixture.example:443 2001:db8::7 - - [24/Jan/2022:03:56:53 +0000] "OPTIONS * HTTP/1.1" 204 - "-" "fixture \"agent\""'
        + b"\r\n"
    )
    result = parse(parser, raw, "apache_access", "http_request")
    assert result.status is ParseStatus.PARSED
    record = result.parsed_record
    assert record.evidence.matched_rules == ("apache.access.vhost_combined",)
    assert record.raw_record.raw_payload == raw
    assert record.data["vhost"] == "fixture.example:443"
    assert record.data["remote_addr"] == "2001:db8::7"
    assert record.data["request_target"] == "*"
    assert record.data["status_code"] == 204
    assert record.data["response_bytes"] == "-"
    assert record.data["user_agent"] == r"fixture \"agent\""


def test_openssh_alias_uses_canonical_event_type_in_guard(parser):
    result = parse(
        parser,
        b"Jan 7 13:02:09 host sshd[1]: Accepted password for fixture from 192.0.2.5 port 1010 ssh2\n",
        "openssh",
        "ssh-accepted",
    )
    assert result.status is ParseStatus.PARSED
    assert result.parsed_record.original_event_type == "ssh_login_accepted"
    assert result.parsed_record.raw_record.log_type_hint == "ssh-accepted"


def test_unknown_route_is_still_explicit(parser):
    result = parse(parser, AUDIT_HEADER + b"msg='acct=fixture'", hint="unknown")
    assert result.status is ParseStatus.REJECTED
    assert result.error_code is ParseErrorCode.PARSER_ROUTE_NOT_FOUND
    assert result.parsed_record is None
