from typing import Protocol

from ..decoder.models import DecodeResult
from .models import AdaptResult
from .profile_loader import LoadedProfile


class Adapter(Protocol):
    def adapt(
        self,
        decoded: DecodeResult,
        selected: LoadedProfile,
    ) -> AdaptResult:
        """Apply the selected profile to a successfully decoded record."""
        ...
