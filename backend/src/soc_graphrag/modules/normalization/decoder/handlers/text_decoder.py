from soc_graphrag.modules.raw_ingestion.models import RawRecord

from ..models import (
    DecodedPayload,
    DecodeErrorCode,
    DecodeResult,
    DecodeStatus,
    PayloadKind,
)


class TextDecoder:
    """Return valid UTF-8 text without changing its characters or line endings."""

    def decode(self, record: RawRecord, text: str) -> DecodeResult:
        if not text.strip() or "\x00" in text:
            return DecodeResult(
                record,
                DecodeStatus.REJECTED,
                error_code=DecodeErrorCode.INVALID_TEXT,
            )
        return DecodeResult(
            record, DecodeStatus.DECODED, payload=DecodedPayload(PayloadKind.TEXT, text)
        )
