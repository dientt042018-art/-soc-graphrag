from typing import Protocol

from pydantic import JsonValue

from .config_models import ParserConfig
from .models import ParserFailure, ParserOutput


class Parser(Protocol):
    def parse(
        self, payload: dict[str, JsonValue] | str, *, config: ParserConfig | None
    ) -> ParserOutput | ParserFailure:
        """Parse detached input with the resolved config, if the route declares one."""
        ...
