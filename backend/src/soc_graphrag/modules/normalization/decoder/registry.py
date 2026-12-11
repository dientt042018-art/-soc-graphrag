import re

from .base import DecoderHandler
from .handlers.json_decoder import JsonDecoder
from .handlers.text_decoder import TextDecoder

HTTP_TOKEN_PATTERN = r"[!#$%&'*+.^_\x60|~0-9a-z-]+"
MEDIA_TYPE_PATTERN = rf"{HTTP_TOKEN_PATTERN}/{HTTP_TOKEN_PATTERN}"

_MEDIA_TYPE = re.compile(MEDIA_TYPE_PATTERN, re.IGNORECASE | re.ASCII)


class DecoderRegistry:
    """Register handlers by bare media type during decoder configuration."""

    def __init__(self) -> None:
        self._handlers: dict[str, DecoderHandler] = {}

    def register(self, media_type: str, handler: DecoderHandler) -> None:
        key = media_type.strip(" \t")
        if _MEDIA_TYPE.fullmatch(key) is None:
            raise ValueError("Expected a bare media type")
        key = key.lower()
        if key in self._handlers:
            raise ValueError("A decoder is already registered for this media type")
        self._handlers[key] = handler

    def get(self, media_type: str) -> DecoderHandler | None:
        return self._handlers.get(media_type.strip(" \t").lower())


def create_default_registry() -> DecoderRegistry:
    registry = DecoderRegistry()
    registry.register("application/json", JsonDecoder())
    registry.register("text/plain", TextDecoder())
    return registry
