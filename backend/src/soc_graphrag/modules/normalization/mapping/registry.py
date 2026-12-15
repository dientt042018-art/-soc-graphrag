"""Keep a preflighted CDM5 mapping set and its schema together."""

from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Self
from zoneinfo import ZoneInfo

from soc_graphrag.cdm_core.contracts import (
    ClassificationEngine,
    ConfigPreflight,
    ConfigurationError,
    CoreEventBuilder,
    MappingReference,
    MappingRuntime,
    PreparedMapping,
    RuleIndex,
)
from soc_graphrag.cdm_core.resources import MAPPING_DIRECTORY
from soc_graphrag.cdm_core.schema_snapshot import SchemaSnapshot, load_schema


@dataclass(frozen=True, slots=True)
class MappingRegistry:
    schema: SchemaSnapshot
    mappings: tuple[PreparedMapping, ...]
    _index: RuleIndex = field(repr=False)

    @classmethod
    def from_directory(
        cls,
        directory: Path = MAPPING_DIRECTORY,
        *,
        allow_draft: bool = False,
        schema: SchemaSnapshot | None = None,
    ) -> Self:
        if not directory.is_absolute() or not directory.is_dir():
            raise ConfigurationError(
                "MAPPING_DIRECTORY_INVALID",
                str(directory),
                "Expected an existing absolute mapping directory",
            )
        directory = directory.resolve()
        paths = tuple(
            sorted(
                path
                for path in directory.rglob("*")
                if path.suffix.lower() in {".yaml", ".yml"} and path.is_file()
            )
        )
        if not paths:
            raise ConfigurationError(
                "MAPPING_DIRECTORY_EMPTY",
                str(directory),
                "Expected at least one mapping YAML",
            )
        schema = load_schema() if schema is None else schema
        preflight = ConfigPreflight(schema.registry)
        mappings = []
        for path in paths:
            if not path.resolve().is_relative_to(directory):
                raise ConfigurationError(
                    "MAPPING_PATH_OUTSIDE_DIRECTORY",
                    str(path),
                    "Mapping escapes the resource directory",
                )
            mappings.append(preflight.load(path, allow_draft=allow_draft))
        prepared = tuple(mappings)
        return cls(schema, prepared, RuleIndex(prepared))

    @property
    def references(self) -> tuple[MappingReference, ...]:
        return tuple(ref for mapping in self.mappings for ref in mapping.references)

    def get_prepared(self, reference: MappingReference) -> PreparedMapping | None:
        return self._index.get_prepared(reference)

    def classifier(self) -> ClassificationEngine:
        return ClassificationEngine(self._index)

    def event_builder(self) -> CoreEventBuilder:
        return CoreEventBuilder(self._index, self.schema.registry)

    def runtime(
        self, *, time_zones: Mapping[str, ZoneInfo] | None = None
    ) -> MappingRuntime:
        return MappingRuntime(self._index, self.schema.registry, time_zones=time_zones)
