from copy import deepcopy

from pydantic import ConfigDict, JsonValue, TypeAdapter, ValidationError

from ..decoder.models import PayloadKind
from ..source_adapter.models import AdaptResult, AdaptStatus, ParserRoute
from ..source_adapter.registry import ProfileRegistry
from .config_loader import LoadedParserConfig
from .config_registry import ParserConfigRegistry
from .models import (
    ParsedRecord,
    ParseErrorCode,
    ParseResult,
    ParserFailure,
    ParserOutput,
    ParserRouteIssue,
    ParseStatus,
)
from .registry import ParserRegistration, ParserRegistry

_JSON_OBJECT = TypeAdapter(dict[str, JsonValue], config=ConfigDict(allow_inf_nan=False))


class ParserService:
    def __init__(
        self,
        registry: ParserRegistry,
        config_registry: ParserConfigRegistry | None = None,
    ) -> None:
        self._registry = registry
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

    def preflight(self, profiles: ProfileRegistry) -> tuple[ParserRouteIssue, ...]:
        issues = []
        for loaded in profiles.profiles:
            profile = loaded.profile
            route = profile.parser
            result = self._resolve_route(route, profile.adaptation.output_kind)
            if isinstance(result, ParseErrorCode):
                issues.append(
                    ParserRouteIssue(
                        loaded.reference, route.family, route.parser_config_id, result
                    )
                )
        return tuple(issues)

    def parse(self, adapted: AdaptResult) -> ParseResult:
        if adapted.status is not AdaptStatus.ADAPTED:
            return ParseResult(
                ParseStatus.REJECTED,
                error_code=ParseErrorCode.UPSTREAM_ADAPTATION_FAILED,
            )

        record = adapted.adapted_record
        assert record is not None
        resolved = self._resolve_route(record.parser_route, record.payload_kind)
        if isinstance(resolved, ParseErrorCode):
            status = (
                ParseStatus.REJECTED
                if resolved is ParseErrorCode.PAYLOAD_KIND_MISMATCH
                else ParseStatus.CONFIGURATION_ERROR
            )
            return ParseResult(status, error_code=resolved)

        parser, loaded = resolved
        config = loaded.config if loaded is not None else None
        outcome = parser.handler.parse(deepcopy(record.payload), config=config)
        if isinstance(outcome, ParserFailure):
            return ParseResult(ParseStatus.REJECTED, error_code=outcome.code)
        if not isinstance(outcome, ParserOutput):
            raise TypeError("Parser must return ParserOutput or ParserFailure")
        if config is not None and outcome.kind is not config.record_kind:
            raise ValueError("Parser output record kind does not match the config")
        try:
            data = _JSON_OBJECT.validate_python(outcome.data, strict=True)
        except ValidationError:
            raise ValueError("Parser output must contain a JSON object") from None

        return ParseResult(
            ParseStatus.PARSED,
            parsed_record=ParsedRecord(
                adapted=record,
                data=data,
                kind=outcome.kind,
                parser_reference=parser.reference,
                evidence=outcome.evidence,
                original_event_type=outcome.original_event_type,
                parser_config_reference=loaded.reference
                if loaded is not None
                else None,
                issues=(*record.issues, *outcome.issues),
            ),
        )
