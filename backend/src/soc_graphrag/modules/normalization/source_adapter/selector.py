from pydantic import JsonValue

from soc_graphrag.modules.raw_ingestion.models import SourceSnapshot

from ..decoder.models import DecodeResult, DecodeStatus
from .json_pointer import InvalidArrayIndex, PointerResult, resolve_pointer
from .models import (
    DetectionConfig,
    ProfileSelectionResult,
    ProfileSelectionStatus,
    ProfileSelectorConfig,
    SelectionEvidence,
)
from .registry import ProfileRegistry


def _matches_source(config: ProfileSelectorConfig, source: SourceSnapshot) -> bool:
    return (
        config.producer_hint is None or config.producer_hint == source.producer_hint
    ) and (
        config.source_type_hint is None
        or config.source_type_hint == source.source_type_hint
    )


def _matches_detection(config: DetectionConfig, document: JsonValue) -> bool:
    try:
        for pointer in config.required_paths:
            if resolve_pointer(document, pointer) is PointerResult.MISSING:
                return False
        for pointer, expected in config.equals.items():
            value = resolve_pointer(document, pointer)
            if type(value) is not type(expected) or value != expected:
                return False
    except InvalidArrayIndex:
        return False
    return True


class ProfileSelector:
    def __init__(self, registry: ProfileRegistry) -> None:
        self._registry = registry

    def select(self, decoded: DecodeResult) -> ProfileSelectionResult:
        if decoded.status is not DecodeStatus.DECODED:
            return ProfileSelectionResult(ProfileSelectionStatus.UPSTREAM_DECODE_FAILED)
        payload = decoded.payload
        assert payload is not None

        source = decoded.raw_record.source
        by_source = [
            entry
            for entry in self._registry.profiles
            if _matches_source(entry.profile.selector, source)
        ]
        if not by_source:
            return ProfileSelectionResult(ProfileSelectionStatus.PROFILE_NOT_FOUND)

        by_kind = [
            entry
            for entry in by_source
            if entry.profile.selector.payload_kind is payload.kind
        ]
        if not by_kind:
            return ProfileSelectionResult(ProfileSelectionStatus.PAYLOAD_KIND_MISMATCH)

        matches = [
            entry
            for entry in by_kind
            if _matches_detection(entry.profile.detection, payload.value)
        ]
        if not matches:
            return ProfileSelectionResult(ProfileSelectionStatus.STRUCTURE_MISMATCH)
        if len(matches) != 1:
            return ProfileSelectionResult(ProfileSelectionStatus.PROFILE_AMBIGUOUS)

        selected = matches[0]
        config = selected.profile.selector
        fields = ()
        if config.producer_hint is not None:
            fields += ("producer_hint",)
        if config.source_type_hint is not None:
            fields += ("source_type_hint",)
        return ProfileSelectionResult(
            ProfileSelectionStatus.SELECTED,
            profile_reference=selected.reference,
            evidence=SelectionEvidence(
                metadata_fields=fields,
                payload_kind=payload.kind,
                required_paths_matched=len(selected.profile.detection.required_paths),
                equals_matched=len(selected.profile.detection.equals),
            ),
        )
