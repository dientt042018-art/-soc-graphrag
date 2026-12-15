from ..decoder.models import DecodeResult, DecodeStatus
from .base import Adapter
from .generic_adapter import GenericAdapter
from .models import AdaptErrorCode, AdaptResult, AdaptStatus
from .registry import ProfileRegistry


class SourceAdapterService:
    def __init__(
        self, registry: ProfileRegistry, *, adapter: Adapter | None = None
    ) -> None:
        self._registry = registry
        self._adapter = adapter if adapter is not None else GenericAdapter()

    def adapt(self, decoded: DecodeResult) -> AdaptResult:
        if decoded.status is not DecodeStatus.DECODED:
            return AdaptResult(
                AdaptStatus.REJECTED, error_code=AdaptErrorCode.UPSTREAM_DECODE_FAILED
            )
        payload = decoded.payload
        assert payload is not None
        raw = decoded.raw_record
        matches = []
        for loaded in self._registry.profiles:
            selector = loaded.profile.selector
            if (
                selector.producer_hint == raw.source.producer_hint
                and selector.payload_kind is payload.kind
                and (
                    selector.log_type_hint is None
                    or selector.log_type_hint == raw.log_type_hint
                )
                and (
                    selector.source_type_hint is None
                    or selector.source_type_hint == raw.source.source_type_hint
                )
            ):
                matches.append(loaded)
        if not matches:
            return AdaptResult(AdaptStatus.BYPASSED, decoded=decoded)
        if len(matches) > 1:
            return AdaptResult(
                AdaptStatus.CONFIGURATION_ERROR,
                error_code=AdaptErrorCode.PROFILE_AMBIGUOUS,
            )
        return self._adapter.adapt(decoded, matches[0])
