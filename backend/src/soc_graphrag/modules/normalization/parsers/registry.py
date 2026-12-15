from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Self

from ..decoder.models import PayloadKind
from .base import Parser
from .handlers.key_value_parser import KeyValueParser
from .handlers.structured_parser import StructuredParser
from .handlers.text_parser import TextParser
from .models import ParserReference


@dataclass(frozen=True, slots=True)
class ParserRegistration:
    reference: ParserReference
    payload_kinds: frozenset[PayloadKind]
    handler: Parser = field(repr=False)
    requires_config: bool = False


class ParserRegistry:
    """Register parser implementations explicitly during setup."""

    def __init__(self) -> None:
        self._registrations: dict[str, ParserRegistration] = {}

    def register(
        self,
        family: str,
        handler: Parser,
        *,
        implementation_id: str,
        version: str,
        payload_kinds: Iterable[PayloadKind],
        requires_config: bool = False,
    ) -> None:
        reference = ParserReference(
            family=family, implementation_id=implementation_id, version=version
        )
        if family in self._registrations:
            raise ValueError("A parser is already registered for this family")
        kinds = frozenset(payload_kinds)
        if not kinds or any(not isinstance(kind, PayloadKind) for kind in kinds):
            raise ValueError("Parser registration requires valid payload kinds")
        self._registrations[family] = ParserRegistration(
            reference, kinds, handler, requires_config
        )

    def get(self, family: str) -> ParserRegistration | None:
        return self._registrations.get(family)

    @classmethod
    def defaults(cls) -> Self:
        registry = cls()
        registry.register(
            "structured",
            StructuredParser(),
            implementation_id="structured.generic",
            version="1.0.0",
            payload_kinds=(PayloadKind.JSON_OBJECT,),
            requires_config=True,
        )
        registry.register(
            "text",
            TextParser(),
            implementation_id="text.generic",
            version="1.0.0",
            payload_kinds=(PayloadKind.TEXT,),
            requires_config=True,
        )
        registry.register(
            "key_value",
            KeyValueParser(),
            implementation_id="key_value.audit",
            version="1.0.0",
            payload_kinds=(PayloadKind.TEXT,),
            requires_config=True,
        )
        return registry
