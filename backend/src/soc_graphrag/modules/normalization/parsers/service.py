from copy import deepcopy

from pydantic import ConfigDict, JsonValue, TypeAdapter, ValidationError

from ..decoder.models import DecodeResult, DecodeStatus, PayloadKind
from ..source_adapter.models import AdaptedRecord, AdaptResult, AdaptStatus
from .config_loader import LoadedParserConfig
from .config_registry import ParserConfigRegistry
from .models import (
    ParsedRecord,
    ParseErrorCode,
    ParseResult,
    ParserFailure,
    ParserOutput,
    ParserRoute,
    ParserRouteIssue,
    ParseStatus,
)
from .registry import ParserRegistration, ParserRegistry

_JSON_OBJECT = TypeAdapter(dict[str, JsonValue], config=ConfigDict(allow_inf_nan=False))


_DEFAULT_ROUTES = (
    ParserRoute(
        "suricata",
        "flow",
        PayloadKind.JSON_OBJECT,
        "structured",
        "suricata.eve.flow",
        "eve_json",
    ),
    ParserRoute(
        "suricata",
        "alert",
        PayloadKind.JSON_OBJECT,
        "structured",
        "suricata.eve.alert",
        "eve_json",
    ),
    ParserRoute(
        "suricata",
        "dns",
        PayloadKind.JSON_OBJECT,
        "structured",
        "suricata.eve.dns",
        "eve_json",
    ),
    ParserRoute(
        "linux_audit",
        "user_auth",
        PayloadKind.TEXT,
        "key_value",
        "linux.audit.pam",
        "audit_text",
    ),
    ParserRoute(
        "linux_audit",
        "user_acct",
        PayloadKind.TEXT,
        "key_value",
        "linux.audit.pam",
        "audit_text",
    ),
    ParserRoute(
        "linux_audit",
        "user_start",
        PayloadKind.TEXT,
        "key_value",
        "linux.audit.pam",
        "audit_text",
    ),
    ParserRoute(
        "apache_access",
        "http_request",
        PayloadKind.TEXT,
        "text",
        "apache.access.request",
        "apache_access_text",
    ),
    ParserRoute(
        "openssh",
        "ssh_login_accepted",
        PayloadKind.TEXT,
        "text",
        "openssh.auth.accepted",
        "syslog_text",
        ("ssh-accepted",),
    ),
    ParserRoute(
        "ansible",
        "host_facts_snapshot",
        PayloadKind.JSON_OBJECT,
        "structured",
        "ansible.facts.host",
        "gathered_facts_json",
        ("ansible-facts",),
    ),
)


class ParserService:
    def __init__(
        self,
        registry: ParserRegistry,
        config_registry: ParserConfigRegistry | None = None,
        *,
        routes: tuple[ParserRoute, ...] = _DEFAULT_ROUTES,
    ) -> None:
        self._registry = registry
        self._routes = routes
        self._configs = (
            config_registry if config_registry is not None else ParserConfigRegistry()
        )

    def _resolve_route(
        self, route: ParserRoute, payload_kind: PayloadKind
    ) -> tuple[ParserRegistration, LoadedParserConfig | None] | ParseErrorCode:
        parser = self._registry.get(route.family)
        if parser is None:
            return ParseErrorCode.PARSER_NOT_FOUND
        if payload_kind not in parser.payload_kinds:
            return ParseErrorCode.PAYLOAD_KIND_MISMATCH
        if route.parser_config_id is None:
            if parser.requires_config:
                return ParseErrorCode.PARSER_CONFIG_NOT_FOUND
            return parser, None

        loaded = self._configs.get(route.parser_config_id)
        if loaded is None:
            return ParseErrorCode.PARSER_CONFIG_NOT_FOUND
        if loaded.config.family != route.family:
            return ParseErrorCode.PARSER_CONFIG_FAMILY_MISMATCH
        return parser, loaded

    def preflight(self) -> tuple[ParserRouteIssue, ...]:
        issues = []
        keys = set()
        for route in self._routes:
            result = self._resolve_route(route, route.payload_kind)
            if isinstance(result, ParseErrorCode):
                issues.append(ParserRouteIssue(route, result))
            for hint in (route.log_type, *route.legacy_log_types):
                key = (route.producer, hint)
                if key in keys:
                    issues.append(
                        ParserRouteIssue(route, ParseErrorCode.PARSER_ROUTE_AMBIGUOUS)
                    )
                keys.add(key)
        return tuple(issues)

    def parse(self, record: DecodeResult | AdaptedRecord | AdaptResult) -> ParseResult:
        if isinstance(record, AdaptResult):
            if record.status is AdaptStatus.BYPASSED:
                assert record.decoded is not None
                record = record.decoded
            elif record.status is AdaptStatus.ADAPTED:
                assert record.adapted_record is not None
                record = record.adapted_record
            else:
                return ParseResult(
                    ParseStatus.REJECTED,
                    error_code=ParseErrorCode.UPSTREAM_ADAPTATION_FAILED,
                )

        adapted = record if isinstance(record, AdaptedRecord) else None
        decoded = adapted.decoded if adapted is not None else record
        assert isinstance(decoded, DecodeResult)
        if decoded.status is not DecodeStatus.DECODED:
            return ParseResult(
                ParseStatus.REJECTED, error_code=ParseErrorCode.UPSTREAM_DECODE_FAILED
            )
        assert decoded.payload is not None
        payload = adapted.payload if adapted is not None else decoded.payload.value
        kind = adapted.payload_kind if adapted is not None else decoded.payload.kind
        raw = decoded.raw_record
        matches = [
            route
            for route in self._routes
            if route.producer == raw.source.producer_hint
            and raw.log_type_hint in (route.log_type, *route.legacy_log_types)
        ]
        if not matches:
            return ParseResult(
                ParseStatus.REJECTED, error_code=ParseErrorCode.PARSER_ROUTE_NOT_FOUND
            )
        if len(matches) > 1:
            return ParseResult(
                ParseStatus.CONFIGURATION_ERROR,
                error_code=ParseErrorCode.PARSER_ROUTE_AMBIGUOUS,
            )

        route = matches[0]
        resolved = (
            self._resolve_route(route, kind)
            if kind is route.payload_kind
            else ParseErrorCode.PAYLOAD_KIND_MISMATCH
        )
        if isinstance(resolved, ParseErrorCode):
            status = (
                ParseStatus.REJECTED
                if resolved is ParseErrorCode.PAYLOAD_KIND_MISMATCH
                else ParseStatus.CONFIGURATION_ERROR
            )
            return ParseResult(status, error_code=resolved)

        parser, loaded = resolved
        config = loaded.config if loaded is not None else None
        outcome = parser.handler.parse(deepcopy(payload), config=config)
        if isinstance(outcome, ParserFailure):
            return ParseResult(ParseStatus.REJECTED, error_code=outcome.code)
        if not isinstance(outcome, ParserOutput):
            raise TypeError("Parser must return ParserOutput or ParserFailure")
        if (
            outcome.original_event_type is not None
            and outcome.original_event_type != route.log_type
        ):
            return ParseResult(
                ParseStatus.REJECTED,
                error_code=ParseErrorCode.UNSUPPORTED_RECORD_TYPE,
            )
        if config is not None and outcome.kind is not config.record_kind:
            raise ValueError("Parser output record kind does not match the config")
        try:
            data = _JSON_OBJECT.validate_python(outcome.data, strict=True)
        except ValidationError:
            raise ValueError("Parser output must contain a JSON object") from None

        return ParseResult(
            ParseStatus.PARSED,
            parsed_record=ParsedRecord(
                decoded=decoded,
                adapted=adapted,
                data=data,
                kind=outcome.kind,
                parser_reference=parser.reference,
                evidence=outcome.evidence,
                original_event_type=route.log_type,
                mapping_source_type=route.mapping_source_type,
                parser_config_reference=loaded.reference
                if loaded is not None
                else None,
                issues=(*decoded.warnings, *outcome.issues),
            ),
        )
