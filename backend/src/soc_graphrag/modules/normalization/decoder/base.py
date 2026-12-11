from typing import Protocol

from soc_graphrag.modules.raw_ingestion.models import RawRecord

from .models import DecodeResult


class DecoderHandler(Protocol):
    def decode(self, record: RawRecord, text: str) -> DecodeResult:
        """Handle validated UTF-8 text and retain the original record in the result."""
        ...
