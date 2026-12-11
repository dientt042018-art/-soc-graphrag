"""Read the JSON-compatible subset of block and flow YAML."""

import math
import re
from pathlib import Path

import yaml
from pydantic import ValidationError
from yaml.events import AliasEvent
from yaml.nodes import ScalarNode

from .models import ConfigurationError, MappingConfig

_TAG = "tag:yaml.org,2002:"
_INTEGER = r"-?(?:0|[1-9][0-9]*)"
_RESOLVERS = {
    "null": (r"(?:null|)", ["n", ""]),
    "bool": (r"(?:true|false)", list("tf")),
    "int": (_INTEGER, list("-0123456789")),
    "float": (
        _INTEGER + r"(?:\.[0-9]+(?:[eE][+-]?[0-9]+)?|[eE][+-]?[0-9]+)",
        list("-0123456789"),
    ),
}
_TAGS = {_TAG + name for name in (*_RESOLVERS, "map", "seq", "str")}
_NON_FINITE = {".nan", ".inf", "-.inf", "+.inf"}


class _ConfigLoader(yaml.SafeLoader):
    yaml_implicit_resolvers = {}

    def __init__(self, raw: str, max_depth: int):
        super().__init__(raw)
        self._max_depth = max_depth
        self._depth = 0

    def compose_node(self, parent, index):
        event = self.peek_event()
        location = (
            f"line {event.start_mark.line + 1}, column {event.start_mark.column + 1}"
        )
        if isinstance(event, AliasEvent):
            raise ConfigurationError("YAML_ALIAS", location, "Aliases are unsupported")
        if event.anchor is not None:
            raise ConfigurationError("YAML_ANCHOR", location, "Anchors are unsupported")
        if event.tag is not None and event.tag not in _TAGS:
            raise ConfigurationError(
                "YAML_TAG", location, "Only JSON-compatible standard tags are supported"
            )
        if self._depth >= self._max_depth:
            raise ConfigurationError(
                "CONFIG_DEPTH", location, f"Maximum YAML depth is {self._max_depth}"
            )
        self._depth += 1
        try:
            return super().compose_node(parent, index)
        finally:
            self._depth -= 1

    def construct_object(self, node, deep=False):
        if isinstance(node, ScalarNode):
            key = node.tag.removeprefix(_TAG)
            pattern = _RESOLVERS.get(key)
            invalid = pattern and re.fullmatch(pattern[0], node.value) is None
            if invalid or (node.style is None and node.value.casefold() in _NON_FINITE):
                raise ConfigurationError(
                    "INVALID_SCALAR",
                    f"line {node.start_mark.line + 1}",
                    "Expected a JSON scalar",
                )
        value = super().construct_object(node, deep=deep)
        if type(value) is float and not math.isfinite(value):
            raise ConfigurationError(
                "INVALID_SCALAR",
                f"line {node.start_mark.line + 1}",
                "Number is not finite",
            )
        return value

    def construct_mapping(self, node, deep=False):
        mapping = {}
        for key_node, value_node in node.value:
            location = f"line {key_node.start_mark.line + 1}"
            key = self.construct_object(key_node, deep=deep)
            if type(key) is not str:
                raise ConfigurationError(
                    "YAML_KEY_TYPE", location, "Mapping keys must be strings"
                )
            if key == "<<" and key_node.style is None:
                raise ConfigurationError(
                    "YAML_MERGE_KEY", location, "Merge keys are unsupported"
                )
            if key in mapping:
                raise ConfigurationError(
                    "DUPLICATE_YAML_KEY", location, f"Duplicate key {key!r}"
                )
            mapping[key] = self.construct_object(value_node, deep=deep)
        return mapping


for _name, (_pattern, _initials) in _RESOLVERS.items():
    _ConfigLoader.add_implicit_resolver(
        _TAG + _name, re.compile(_pattern + r"\Z"), _initials
    )


def read_config(
    path: Path, max_bytes: int, max_depth: int
) -> tuple[MappingConfig, bytes]:
    try:
        with path.open("rb") as source:
            raw = source.read(max_bytes + 1)
    except OSError as error:
        raise ConfigurationError("CONFIG_READ", str(path), str(error)) from error
    if len(raw) > max_bytes:
        raise ConfigurationError(
            "CONFIG_SIZE", str(path), f"Maximum config size is {max_bytes} bytes"
        )
    loader = None
    try:
        loader = _ConfigLoader(raw.decode("utf-8-sig"), max_depth)
        data = loader.get_single_data()
    except (UnicodeError, yaml.YAMLError, ValueError, OverflowError) as error:
        if isinstance(error, ConfigurationError):
            raise
        mark = getattr(error, "problem_mark", None)
        where = f"{path}, line {mark.line + 1}" if mark else str(path)
        raise ConfigurationError(
            "INVALID_YAML", where, "Expected one valid UTF-8 YAML document"
        ) from error
    finally:
        if loader is not None:
            loader.dispose()
    try:
        return MappingConfig.model_validate(data), raw
    except ValidationError as error:
        issue = error.errors(include_url=False, include_input=False)[0]
        location = ".".join(map(str, issue["loc"])) or str(path)
        raise ConfigurationError("CONFIG_STRUCTURE", location, issue["msg"]) from error
