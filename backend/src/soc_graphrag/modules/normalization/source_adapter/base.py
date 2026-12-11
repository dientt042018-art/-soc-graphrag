from typing import Protocol

from ..decoder.models import DecodeResult
from .models import AdaptResult, SelectionEvidence
from .profile_loader import LoadedProfile


class Adapter(Protocol):
    def adapt(
        self,
        decoded: DecodeResult,
        selected: LoadedProfile,
        evidence: SelectionEvidence,
    ) -> AdaptResult:
        """Apply the selected profile to a successfully decoded record."""
        ...
