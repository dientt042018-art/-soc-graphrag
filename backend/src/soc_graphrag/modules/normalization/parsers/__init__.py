"""Parser contracts and explicit family dispatch for normalization."""

from .config_loader import ConfigValidators, load_parser_config
from .config_registry import ParserConfigRegistry
from .registry import ParserRegistry
from .service import ParserService

__all__ = [
    "ConfigValidators",
    "ParserConfigRegistry",
    "ParserRegistry",
    "ParserService",
    "load_parser_config",
]
