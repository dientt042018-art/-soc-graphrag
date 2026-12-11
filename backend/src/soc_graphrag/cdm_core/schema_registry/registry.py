"""Schema lookups for the CDM OCSF 1.7.0 proof of concept."""

import json
import re
from copy import deepcopy
from pathlib import Path

from ..resources import SCHEMA_PATH as DEFAULT_SCHEMA_PATH

_PATH_SEGMENT = re.compile(r"[a-z0-9_]+")


class SchemaRegistry:
    """Load the compiled schema once per instance and return detached definitions."""

    def __init__(self, schema_path: str | Path = DEFAULT_SCHEMA_PATH) -> None:
        path = Path(schema_path)
        with path.open(encoding="utf-8") as source:
            try:
                schema = json.load(source)
            except json.JSONDecodeError as error:
                raise ValueError(
                    f"Invalid JSON in compiled schema {path}: {error}"
                ) from error

        if not isinstance(schema, dict):
            raise ValueError(f"Expected a JSON object in compiled schema {path}")
        if schema.get("version") != "1.7.0" or schema.get("compile_version") != 1:
            raise ValueError(
                f"Expected OCSF 1.7.0 with compile_version 1 in {path}, "
                f"got version {schema.get('version')!r} and {schema.get('compile_version')!r}"
            )

        self._classes = schema["classes"]
        self._objects = schema["objects"]
        self._dictionary_attributes = schema["dictionary"]["attributes"]
        self._dictionary_types = schema["dictionary"]["types"]["attributes"]
        self._class_keys_by_uid = {}
        for name, event_class in self._classes.items():
            uid = event_class.get("uid")
            if type(uid) is not int or uid in self._class_keys_by_uid:
                raise ValueError(
                    f"Invalid or duplicate class UID {uid!r} for {name!r} in {path}"
                )
            self._class_keys_by_uid[uid] = name

    def _class_for_uid(self, uid: int) -> dict:
        if type(uid) is not int:
            raise TypeError(f"Event class UID must be an integer, got {uid!r}")
        try:
            return self._classes[self._class_keys_by_uid[uid]]
        except KeyError:
            raise KeyError(f"Unknown event class UID {uid}") from None

    def get_class_by_uid(self, uid: int) -> dict:
        return deepcopy(self._class_for_uid(uid))

    def get_class_by_name(self, name: str) -> dict:
        """Look up the exact compiled key, including any extension prefix."""
        try:
            return deepcopy(self._classes[name])
        except KeyError:
            raise KeyError(f"Unknown event class name {name!r}") from None

    def get_object(self, object_name: str) -> dict:
        try:
            return deepcopy(self._objects[object_name])
        except KeyError:
            raise KeyError(f"Unknown object type {object_name!r}") from None

    def _walk_path(
        self, class_uid: int, path: str
    ) -> list[tuple[str, str | None, dict]]:
        parts = path.split(".") if isinstance(path, str) else []
        if not parts or not all(_PATH_SEGMENT.fullmatch(part) for part in parts):
            raise ValueError(
                f"Expected a dot-separated schema attribute path, got {path!r}"
            )

        definition = self._class_for_uid(class_uid)
        owner = None
        steps = []
        for index, name in enumerate(parts):
            attribute = definition["attributes"].get(name)
            if attribute is None:
                prefix = ".".join(parts[: index + 1])
                raise KeyError(
                    f"Unknown attribute {prefix!r} in path {path!r} for class UID {class_uid}"
                )
            steps.append((name, owner, attribute))
            if index == len(parts) - 1:
                break
            owner = attribute.get("object_type")
            if not owner:
                prefix = ".".join(parts[: index + 1])
                raise ValueError(
                    f"Cannot traverse {prefix!r} in path {path!r}: attribute is not an object"
                )
            definition = self._objects[owner]
        return steps

    def resolve_path(self, class_uid: int, path: str) -> dict:
        """Describe the leaf and keep array and profile context for its ancestors."""
        steps = self._walk_path(class_uid, path)
        name, owner, attribute = steps[-1]
        object_type = attribute.get("object_type")
        array_paths = []
        profile_dependencies = {}
        prefix = ""
        for segment, _, step in steps:
            prefix = f"{prefix}.{segment}" if prefix else segment
            if step.get("is_array"):
                array_paths.append(prefix)
            if step.get("profiles"):
                profile_dependencies[prefix] = step["profiles"]

        return deepcopy(
            {
                "path": path,
                "name": name,
                "type": attribute["type"],
                "object_type": object_type,
                "is_object": object_type is not None,
                "requirement": attribute.get("requirement"),
                "is_array": attribute.get("is_array", False),
                "array_paths": array_paths,
                "profiles": attribute.get("profiles", []),
                "profile_dependencies": profile_dependencies,
                "observable_metadata": self._observable_sources(
                    class_uid, path, name, owner, attribute
                ),
            }
        )

    def get_class_profiles(self, class_uid: int) -> list[str]:
        """Return supported profiles. An event declares its profiles in metadata.profiles."""
        return list(self._class_for_uid(class_uid).get("profiles", []))

    def get_class_requirement_summary(self, class_uid: int) -> dict:
        """Group top-level requirements by whether the attribute declares profiles."""
        base = {"required": [], "recommended": [], "optional": []}
        profile_dependent = {}
        for name, attribute in self._class_for_uid(class_uid)["attributes"].items():
            requirement = attribute["requirement"]
            profiles = attribute.get("profiles")
            if profiles:
                profile_dependent[name] = {
                    "requirement": requirement,
                    "profiles": list(profiles),
                }
            else:
                base[requirement].append(name)
        return {"base": base, "profile_dependent": profile_dependent}

    def get_class_constraints(self, class_uid: int) -> dict:
        return deepcopy(self._class_for_uid(class_uid).get("constraints", {}))

    def get_object_constraints(self, object_name: str) -> dict:
        return self.get_object(object_name).get("constraints", {})

    def get_associations(self, class_uid: int) -> dict:
        return deepcopy(self._class_for_uid(class_uid).get("associations", {}))

    def _dictionary_key(self, name: str, attribute: dict) -> str:
        extension = attribute.get("extension")
        return f"{extension}/{name}" if extension else name

    def get_enum(self, class_uid: int, path: str) -> dict:
        """Return the compiled enum with its original JSON string keys."""
        steps = self._walk_path(class_uid, path)
        name, _, attribute = steps[-1]
        if "enum" in attribute:
            return deepcopy(attribute["enum"])

        dictionary_attribute = self._dictionary_attributes.get(
            self._dictionary_key(name, attribute), {}
        )
        attribute_type = attribute["type"]
        if (
            dictionary_attribute.get("type") == attribute_type
            and dictionary_attribute.get("object_type") == attribute.get("object_type")
            and "enum" in dictionary_attribute
        ):
            return deepcopy(dictionary_attribute["enum"])
        return deepcopy(self._dictionary_types.get(attribute_type, {}).get("enum", {}))

    def _observable_sources(
        self,
        class_uid: int,
        path: str,
        name: str,
        owner: str | None,
        attribute: dict,
    ) -> dict:
        class_key = self._class_keys_by_uid[class_uid]
        event_class = self._classes[class_key]
        class_path = ("classes", class_key)
        attribute_path = ("objects", owner) if owner is not None else class_path
        object_type = attribute.get("object_type")
        dictionary_key = self._dictionary_key(name, attribute)
        attribute_type = attribute["type"]
        candidates = (
            (
                "class",
                event_class.get("observables", {}),
                path,
                (*class_path, "observables", path),
            ),
            (
                "attribute",
                attribute,
                "observable",
                (*attribute_path, "attributes", name, "observable"),
            ),
            (
                "object",
                self._objects.get(object_type, {}),
                "observable",
                ("objects", object_type, "observable"),
            ),
            (
                "dictionary_attribute",
                self._dictionary_attributes.get(dictionary_key, {}),
                "observable",
                ("dictionary", "attributes", dictionary_key, "observable"),
            ),
            (
                "dictionary_type",
                self._dictionary_types.get(attribute_type, {}),
                "observable",
                ("dictionary", "types", "attributes", attribute_type, "observable"),
            ),
        )
        return {
            source: {"schema_path": location, "value": definition[key]}
            for source, definition, key, location in candidates
            if key in definition
        }

    def get_observable_metadata(self, class_uid: int, path: str) -> dict:
        """Return each declared source for this path with its original value."""
        return self.resolve_path(class_uid, path)["observable_metadata"]
