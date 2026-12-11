import re
from hashlib import sha256

from soc_graphrag.modules.acquisition.limits import (
    MAX_CONTENT_TYPE_CHARS,
    MAX_RAW_PAYLOAD_BYTES,
)
from soc_graphrag.modules.raw_ingestion.models import RawRecord

from .models import DecodeErrorCode, DecodeResult, DecodeStatus
from .registry import (
    HTTP_TOKEN_PATTERN,
    MEDIA_TYPE_PATTERN,
    DecoderRegistry,
    create_default_registry,
)

_CONTENT_TYPE = re.compile(
    rf"(?P<media>{MEDIA_TYPE_PATTERN})"
    rf'(?:[ \t]*;[ \t]*charset[ \t]*=[ \t]*(?:"(?P<quoted>{HTTP_TOKEN_PATTERN})"|(?P<token>{HTTP_TOKEN_PATTERN})))?',
    re.IGNORECASE | re.ASCII,
)


class PayloadDecoder:
    """Decode the raw bytes of one record. The original record remains the provenance."""

    def __init__(self, registry: DecoderRegistry | None = None) -> None:
        self._registry = registry if registry is not None else create_default_registry()

    def decode(self, raw_record: RawRecord) -> DecodeResult:
        raw = raw_record.raw_payload
        size = len(raw)
        if size == 0:
            return DecodeResult(
                raw_record,
                DecodeStatus.REJECTED,
                error_code=DecodeErrorCode.EMPTY_PAYLOAD,
            )
        if size > MAX_RAW_PAYLOAD_BYTES:
            return DecodeResult(
                raw_record,
                DecodeStatus.REJECTED,
                error_code=DecodeErrorCode.PAYLOAD_TOO_LARGE,
            )
        if (
            size != raw_record.payload_size_bytes
            or sha256(raw).hexdigest() != raw_record.payload_sha256
        ):
            return DecodeResult(
                raw_record,
                DecodeStatus.INTEGRITY_ERROR,
                error_code=DecodeErrorCode.PAYLOAD_INTEGRITY_MISMATCH,
            )

        content_type = raw_record.content_type
        match = _CONTENT_TYPE.fullmatch(content_type.strip(" \t"))
        if match is None or len(content_type) > MAX_CONTENT_TYPE_CHARS:
            return DecodeResult(
                raw_record,
                DecodeStatus.REJECTED,
                error_code=DecodeErrorCode.INVALID_CONTENT_TYPE,
            )
        handler = self._registry.get(match["media"])
        if handler is None:
            return DecodeResult(
                raw_record,
                DecodeStatus.UNSUPPORTED,
                error_code=DecodeErrorCode.UNSUPPORTED_MEDIA_TYPE,
            )
        charset = match["quoted"] or match["token"] or "utf-8"
        if charset.lower() != "utf-8":
            return DecodeResult(
                raw_record,
                DecodeStatus.UNSUPPORTED,
                error_code=DecodeErrorCode.UNSUPPORTED_CHARSET,
            )

        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            return DecodeResult(
                raw_record,
                DecodeStatus.REJECTED,
                error_code=DecodeErrorCode.INVALID_ENCODING,
            )
        return handler.decode(raw_record, text)
