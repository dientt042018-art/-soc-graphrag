from copy import deepcopy

from pydantic import JsonValue

from ..decoder.models import DecodeResult, PayloadKind
from .json_pointer import InvalidArrayIndex, PointerResult, resolve_pointer
from .models import (
    AdaptedRecord,
    AdaptErrorCode,
    AdaptResult,
    AdaptStage,
    AdaptStatus,
    SelectionEvidence,
)
from .profile_loader import LoadedProfile


class GenericAdapter:
    def adapt(
        self,
        decoded: DecodeResult,
        selected: LoadedProfile,
        evidence: SelectionEvidence,
    ) -> AdaptResult:
        assert decoded.payload is not None
        profile = selected.profile
        pointer = profile.adaptation.payload_pointer
        kind = profile.adaptation.output_kind

        try:
            value = resolve_pointer(decoded.payload.value, pointer)
        except InvalidArrayIndex:
            value = PointerResult.MISSING
        if value is PointerResult.MISSING:
            return AdaptResult(
                AdaptStatus.REJECTED,
                AdaptStage.ADAPTATION,
                error_code=AdaptErrorCode.PAYLOAD_PATH_NOT_FOUND,
            )

        payload: dict[str, JsonValue] | str
        if kind is PayloadKind.JSON_OBJECT and isinstance(value, dict):
            payload = deepcopy(value)
        elif kind is PayloadKind.TEXT and isinstance(value, str):
            if not value.strip() or "\x00" in value:
                return AdaptResult(
                    AdaptStatus.REJECTED,
                    AdaptStage.ADAPTATION,
                    error_code=AdaptErrorCode.INVALID_ADAPTED_TEXT,
                )
            payload = value
        else:
            return AdaptResult(
                AdaptStatus.REJECTED,
                AdaptStage.ADAPTATION,
                error_code=AdaptErrorCode.PAYLOAD_KIND_MISMATCH,
            )

        return AdaptResult(
            AdaptStatus.ADAPTED,
            AdaptStage.ADAPTATION,
            adapted_record=AdaptedRecord(
                decoded=decoded,
                profile_reference=selected.reference,
                payload=payload,
                payload_kind=kind,
                payload_pointer=pointer,
                producer_candidate=profile.producer_candidate,
                parser_route=profile.parser,
                selection_evidence=evidence,
                issues=decoded.warnings,
            ),
        )
