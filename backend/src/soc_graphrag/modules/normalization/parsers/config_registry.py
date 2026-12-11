from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType
from typing import Self

from .config_loader import (
    ConfigValidators,
    LoadedParserConfig,
    ParserConfigError,
    ParserConfigErrorCode,
    load_parser_config,
)

MAX_PARSER_CONFIGS = 128


@dataclass(frozen=True, slots=True, init=False)
class ParserConfigRegistry:
    configs: tuple[LoadedParserConfig, ...]
    _by_id: Mapping[str, LoadedParserConfig] = field(repr=False)

    def __init__(self, configs: Iterable[LoadedParserConfig] = ()) -> None:
        entries: dict[str, LoadedParserConfig] = {}
        for entry in configs:
            config_id = entry.reference.config_id
            if config_id in entries:
                raise ParserConfigError(ParserConfigErrorCode.DUPLICATE_CONFIG_ID)
            if len(entries) == MAX_PARSER_CONFIGS:
                raise ParserConfigError(ParserConfigErrorCode.LIMIT_EXCEEDED)
            entries[config_id] = entry

        ordered = dict(sorted(entries.items()))
        object.__setattr__(self, "_by_id", MappingProxyType(ordered))
        object.__setattr__(self, "configs", tuple(ordered.values()))

    @classmethod
    def from_directory(
        cls, directory: Path, validators: ConfigValidators | None = None
    ) -> Self:
        files: list[Path] = []
        try:
            for path in directory.iterdir():
                if path.suffix.lower() == ".json":
                    files.append(path)
                    if len(files) > MAX_PARSER_CONFIGS:
                        raise ParserConfigError(
                            ParserConfigErrorCode.LIMIT_EXCEEDED, directory
                        )
        except OSError:
            raise ParserConfigError(ParserConfigErrorCode.IO_ERROR, directory) from None

        registered = ConfigValidators.defaults() if validators is None else validators
        return cls(load_parser_config(path, registered) for path in sorted(files))

    def get(self, config_id: str) -> LoadedParserConfig | None:
        return self._by_id.get(config_id)
