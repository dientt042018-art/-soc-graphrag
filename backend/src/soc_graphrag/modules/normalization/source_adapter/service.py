from ..decoder.models import DecodeResult
from .base import Adapter
from .generic_adapter import GenericAdapter
from .models import AdaptResult, AdaptStage, AdaptStatus, ProfileSelectionStatus
from .registry import ProfileRegistry
from .selector import ProfileSelector


class SourceAdapterService:
    def __init__(
        self, registry: ProfileRegistry, *, adapter: Adapter | None = None
    ) -> None:
        self._registry = registry
        self._selector = ProfileSelector(registry)
        self._adapter = adapter if adapter is not None else GenericAdapter()

    def adapt(self, decoded: DecodeResult) -> AdaptResult:
        selection = self._selector.select(decoded)
        if selection.status is not ProfileSelectionStatus.SELECTED:
            return AdaptResult(
                AdaptStatus.REJECTED,
                AdaptStage.SELECTION,
                error_code=selection.reason_code,
            )

        reference = selection.profile_reference
        evidence = selection.evidence
        if reference is None or evidence is None:
            raise RuntimeError(
                "Successful profile selection must include reference and evidence"
            )

        selected = self._registry.get(reference.profile_id)
        if selected is None or selected.reference != reference:
            raise RuntimeError(
                "Selected profile reference does not match the registry snapshot"
            )

        return self._adapter.adapt(decoded, selected, evidence)
