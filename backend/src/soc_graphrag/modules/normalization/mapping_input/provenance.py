from hashlib import sha256

from soc_graphrag.cdm_core.contracts import MappingInput

from ..parsers.models import ParsedRecord
from .models import BuildContext


def make_raw_reference(record: ParsedRecord) -> dict[str, str]:
    raw = record.raw_record
    return {
        "kind": "cdm.raw.record.v1",
        "raw_record_id": str(raw.raw_record_id),
        "environment_id": str(raw.source.environment_id),
        "source_id": str(raw.source.source_id),
        "sha256": raw.payload_sha256,
        "adaptation_pointer": record.provenance.payload_pointer,
    }


def make_provenance(
    context: BuildContext, raw_reference: dict[str, str]
) -> dict[str, object]:
    return {
        "processing_run_id": context.processing_run_id,
        "processing_unit_id": context.processing_unit_id,
        "raw_refs": [raw_reference],
    }


def input_digest(event: MappingInput) -> str:
    return sha256(event.model_dump_json(exclude_unset=True).encode("utf-8")).hexdigest()
