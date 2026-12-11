from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType
from typing import Self

from .profile_loader import (
    LoadedProfile,
    ProfileConfigError,
    ProfileConfigErrorCode,
    load_profile,
)

MAX_PROFILES = 128


@dataclass(frozen=True, slots=True, init=False)
class ProfileRegistry:
    profiles: tuple[LoadedProfile, ...]
    _by_id: Mapping[str, LoadedProfile] = field(repr=False)

    def __init__(self, profiles: Iterable[LoadedProfile] = ()) -> None:
        entries: dict[str, LoadedProfile] = {}
        for loaded in profiles:
            profile_id = loaded.profile.profile_id
            if profile_id in entries:
                raise ProfileConfigError(ProfileConfigErrorCode.DUPLICATE_PROFILE_ID)
            if len(entries) == MAX_PROFILES:
                raise ProfileConfigError(ProfileConfigErrorCode.LIMIT_EXCEEDED)
            entries[profile_id] = loaded

        ordered = dict(sorted(entries.items()))
        object.__setattr__(self, "_by_id", MappingProxyType(ordered))
        object.__setattr__(self, "profiles", tuple(ordered.values()))

    @classmethod
    def from_directory(cls, directory: Path) -> Self:
        files: list[Path] = []
        try:
            for path in directory.iterdir():
                if path.suffix.lower() == ".json":
                    files.append(path)
                    if len(files) > MAX_PROFILES:
                        raise ProfileConfigError(
                            ProfileConfigErrorCode.LIMIT_EXCEEDED, directory
                        )
        except OSError:
            raise ProfileConfigError(
                ProfileConfigErrorCode.IO_ERROR, directory
            ) from None
        return cls(load_profile(path) for path in sorted(files))

    def get(self, profile_id: str) -> LoadedProfile | None:
        return self._by_id.get(profile_id)
