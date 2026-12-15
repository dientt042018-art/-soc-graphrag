"""Registry-backed checks for prospective writers and OCSF coverage."""

import re

from ..schema_registry import SchemaRegistry
from .models import ConfigurationError, Issue, MappingConfig
from .transform_catalog import SCALAR_KINDS, TransformOutput

type TargetPath = tuple[str, ...]
_SEGMENT = re.compile(r"[a-z0-9_]+")


def target_path(text: str, location: str) -> TargetPath:
    parts = tuple(text.split("."))
    if not all(_SEGMENT.fullmatch(part) for part in parts):
        raise ConfigurationError(
            "INVALID_TARGET_PATH", location, f"Invalid OCSF attribute path {text!r}"
        )
    return parts


def _overlaps(left: TargetPath, right: TargetPath) -> bool:
    length = min(len(left), len(right))
    return left[:length] == right[:length]


_BUILDER = (
    "class_uid",
    "category_uid",
    "activity_id",
    "type_uid",
    "metadata.version",
    "metadata.product.name",
)
_RESERVED = tuple(
    tuple(path.split("."))
    for path in (
        *_BUILDER,
        "metadata.product",
        "metadata.profiles",
        "unmapped",
        "observables",
    )
)
_INTEGER_TYPES = {"integer_t", "long_t", "port_t", "timestamp_t"}
_STRING_TYPES = {
    "string_t",
    "bytestring_t",
    "datetime_t",
    "email_t",
    "file_hash_t",
    "file_name_t",
    "file_path_t",
    "hostname_t",
    "ip_t",
    "mac_t",
    "process_name_t",
    "resource_uid_t",
    "subnet_t",
    "url_t",
    "username_t",
    "uuid_t",
    "reg_key_path_t",
}


def claim(writers: dict[TargetPath, str], path: TargetPath, rule_id: str) -> None:
    for other, previous in writers.items():
        if _overlaps(path, other):
            raise ConfigurationError(
                "WRITER_CONFLICT",
                rule_id,
                f"{'.'.join(path)} overlaps {'.'.join(other)} from {previous}",
            )
    writers[path] = rule_id


def reserve(writers: dict[TargetPath, str], path: TargetPath, rule_id: str) -> None:
    if any(_overlaps(path, reserved) for reserved in _RESERVED):
        raise ConfigurationError(
            "RESERVED_TARGET",
            rule_id,
            f"{'.'.join(path)} is owned by another component",
        )
    claim(writers, path, rule_id)


class SchemaChecks:
    def __init__(
        self, registry: SchemaRegistry, config: MappingConfig, *,
        activity_id: int | None = None,
    ):
        self.registry = registry
        self.uid = config.target.class_uid
        self.profiles = set(config.target.profiles)
        try:
            registry.get_class_by_uid(self.uid)
        except KeyError as error:
            raise ConfigurationError(
                "UNKNOWN_CLASS", "target.class_uid", str(error)
            ) from error
        allowed = config.target.activity_ids
        for activity in allowed:
            if str(activity) not in registry.get_enum(self.uid, "activity_id"):
                raise ConfigurationError(
                    "UNKNOWN_ACTIVITY", "target.activity_id",
                    f"Activity {activity} is not in class {self.uid}",
                )
            if str(self.uid * 100 + activity) not in registry.get_enum(
                self.uid, "type_uid"
            ):
                raise ConfigurationError(
                    "UNKNOWN_TYPE_UID", "target.activity_id",
                    f"Type UID {self.uid * 100 + activity} is missing",
                )
        if activity_id is not None and activity_id not in allowed:
            raise ConfigurationError(
                "UNKNOWN_ACTIVITY", "target.activity_id",
                "Activity is outside the configured plan",
            )
        self.type_uid = self.uid * 100 + (allowed[0] if activity_id is None else activity_id)
        unsupported = self.profiles - set(registry.get_class_profiles(self.uid))
        if unsupported or len(self.profiles) != len(config.target.profiles):
            raise ConfigurationError(
                "INVALID_PROFILE",
                "target.profiles",
                f"Unsupported or repeated profiles: {sorted(unsupported)}",
            )
        self.planned = {tuple(path.split(".")) for path in _BUILDER}
        if config.target.product.vendor_name:
            self.planned.add(("metadata", "product", "vendor_name"))
        if self.profiles:
            self.planned.add(("metadata", "profiles"))
        self.guaranteed = set(self.planned)
        self.array_items: dict[TargetPath, set[TargetPath]] = {}
        self.warnings = []

    def resolve(self, path: TargetPath, location: str) -> dict:
        text = ".".join(path)
        try:
            leaf = self.registry.resolve_path(self.uid, text)
        except (KeyError, ValueError) as error:
            raise ConfigurationError(
                "UNKNOWN_TARGET_PATH", location, str(error)
            ) from error
        for prefix, profiles in leaf["profile_dependencies"].items():
            if self.profiles.isdisjoint(profiles):
                raise ConfigurationError(
                    "INACTIVE_PROFILE",
                    location,
                    f"{prefix} requires a configured profile from {profiles}",
                )
        return leaf

    def register_array(self, owner: TargetPath) -> None:
        self.planned.add(owner)
        self.array_items[owner] = set()

    def check_scalar(
        self,
        path: TargetPath,
        leaf: dict,
        output: TransformOutput,
        location: str,
        *,
        constant: bool = False,
        item_owner: TargetPath | None = None,
    ) -> None:
        type_name = leaf["type"]
        if leaf["is_object"]:
            raise ConfigurationError(
                "TARGET_TYPE",
                location,
                f"{'.'.join(path)} requires writes to its leaves",
            )
        if type_name in _INTEGER_TYPES:
            kinds = {"integer"}
        elif type_name in _STRING_TYPES:
            kinds = {"string"}
        elif type_name == "float_t":
            kinds = {"integer", "number"}
        elif type_name == "boolean_t":
            kinds = {"boolean"}
        elif type_name == "json_t":
            kinds = SCALAR_KINDS | {"null"}
        else:
            raise ConfigurationError(
                "TARGET_TYPE", location, f"Unsupported primitive type {type_name}"
            )
        if output.kinds is not None and not output.kinds.issubset(kinds):
            raise ConfigurationError(
                "TARGET_TYPE",
                location,
                f"{'.'.join(path)} expects {type_name}, got {sorted(output.kinds)}",
            )
        if output.values is not None:
            enum = self.registry.get_enum(self.uid, ".".join(path))
            if enum and any(str(value) not in enum for value in output.values):
                raise ConfigurationError(
                    "INVALID_ENUM_VALUE",
                    location,
                    f"Value outside enum for {'.'.join(path)}",
                )
        if not constant or output.values != (None,):
            if item_owner is not None:
                self.array_items[item_owner].add(path)
            else:
                self.planned.add(path)
                if constant:
                    self.guaranteed.add(path)

    def check_coverage(self, quality_targets: list[str]) -> None:
        quality_writers = self.planned.union(*self.array_items.values())
        for text in quality_targets:
            path = target_path(text, "quality_policy.required_targets")
            self.resolve(path, text)
            if path not in quality_writers:
                raise ConfigurationError(
                    "UNWRITTEN_QUALITY_TARGET",
                    text,
                    "No writer can provide this quality target",
                )

        summary = self.registry.get_class_requirement_summary(self.uid)
        required = list(summary["base"]["required"])
        required.extend(
            name
            for name, rule in summary["profile_dependent"].items()
            if rule["requirement"] == "required"
            and not self.profiles.isdisjoint(rule["profiles"])
        )
        self._require((), required, self.planned)
        self._constraints(
            (),
            self.registry.get_class_constraints(self.uid),
            self.planned,
            self.guaranteed,
        )
        self._check_objects(self.planned, self.guaranteed)
        for owner, fields in sorted(self.array_items.items()):
            self._check_objects(fields, set(), item_owner=owner)

    def _check_objects(
        self,
        paths: set[TargetPath],
        guaranteed: set[TargetPath],
        *,
        item_owner: TargetPath | None = None,
    ) -> None:
        start_depth = len(item_owner) if item_owner is not None else 1
        prefixes = {
            path[:depth]
            for path in paths
            for depth in range(start_depth, len(path) + 1)
        }
        if item_owner is not None:
            prefixes.add(item_owner)
        for prefix in sorted(prefixes):
            leaf = self.resolve(prefix, ".".join(prefix))
            object_type = leaf["object_type"]
            if object_type is None or (leaf["is_array"] and prefix != item_owner):
                continue
            attributes = self.registry.get_object(object_type)["attributes"]
            required = [
                name
                for name, attribute in attributes.items()
                if attribute["requirement"] == "required"
                and (
                    not attribute.get("profiles")
                    or not self.profiles.isdisjoint(attribute["profiles"])
                )
            ]
            self._require(prefix, required, paths)
            self._constraints(
                prefix,
                self.registry.get_object_constraints(object_type),
                paths,
                guaranteed,
            )

    @staticmethod
    def _covers(paths: set[TargetPath], target: TargetPath) -> bool:
        # A descendant writer creates its ancestors. An ancestor cannot supply a child.
        return any(path[: len(target)] == target for path in paths)

    def _require(
        self, prefix: TargetPath, names: list[str], paths: set[TargetPath]
    ) -> None:
        for name in names:
            path = (*prefix, name)
            if not self._covers(paths, path):
                raise ConfigurationError(
                    "REQUIRED_TARGET_UNCOVERED",
                    ".".join(path),
                    "No writer for this required attribute",
                )

    def _constraints(
        self,
        prefix: TargetPath,
        constraints: dict,
        paths: set[TargetPath],
        guaranteed: set[TargetPath],
    ) -> None:
        location = ".".join(prefix) or f"class {self.uid}"
        for kind, names in constraints.items():
            targets = [(*prefix, *name.split(".")) for name in names]
            possible = sum(self._covers(paths, target) for target in targets)
            definite = sum(self._covers(guaranteed, target) for target in targets)
            if not possible or (kind == "just_one" and definite > 1):
                raise ConfigurationError(
                    "UNSATISFIABLE_CONSTRAINT",
                    location,
                    f"Writer plan cannot satisfy {kind} for {names}",
                )
            if kind == "just_one" and possible > 1:
                self.warnings.append(
                    Issue(
                        code="CONDITIONAL_CONSTRAINT",
                        location=location,
                        severity="warning",
                        message=f"Verify {kind} for {names} on runtime events",
                    )
                )
