from copy import deepcopy

from pydantic import ValidationError

from soc_graphrag.cdm_core.contracts import (
    InputEvidenceIssue,
    MappingInput,
    SourceEvidence,
    TimeEvidence,
    TrustedTimeContext,
)

from ..parsers.models import ParseResult, ParseStatus
from .evidence import (
    InvalidTimeEvidence,
    TimeEvidenceConflict,
    trusted_time,
    upstream_issues,
)
from .models import BuildContext, BuildResult, BuildStatus, PreparationTrace
from .provenance import input_digest, make_provenance, make_raw_reference
from .source_context import (
    SOURCE_TYPE_POLICY,
    SOURCE_TYPE_POLICY_VERSION,
)


class MappingInputBuilder:
    """Build CDM5 contracts using one parsed record and caller-supplied evidence."""

    def build(self, parsed: ParseResult, context: BuildContext) -> BuildResult:
        if parsed.status is not ParseStatus.PARSED:
            return BuildResult(
                BuildStatus.UPSTREAM_FAILED,
                issues=(InputEvidenceIssue("UPSTREAM_PARSE_FAILED", "INSUFFICIENT"),),
            )

        record = parsed.parsed_record
        assert record is not None
        raw_ref = make_raw_reference(record)
        source = record.raw_record.source
        upstream = upstream_issues(record, raw_ref)

        def failure(status: BuildStatus, code: str) -> BuildResult:
            kind = (
                "CONFLICT"
                if status is BuildStatus.EVIDENCE_CONFLICT
                else "INSUFFICIENT"
            )
            return BuildResult(
                status, issues=(*upstream, InputEvidenceIssue(code, kind, (raw_ref,)))
            )

        producer = source.producer_hint
        event_type = record.original_event_type
        source_type = record.mapping_source_type
        if not producer or not event_type or not source_type:
            return failure(BuildStatus.INVALID_INPUT, "SOURCE_METADATA_MISSING")
        config_ref = record.parser_config_reference
        if config_ref is None:
            return failure(BuildStatus.CONFIGURATION_ERROR, "PARSER_CONFIG_NOT_FOUND")
        issues = list(upstream)
        context_data = {
            "environment_id": str(source.environment_id),
            "source_id": str(source.source_id),
            "source_type": source_type,
            "producer_type": producer,
            "original_event_type": event_type,
        }
        # Compatibility with the existing quality gate. This warning is not
        # a request for an approval and does not block mapping.
        issues.append(
            InputEvidenceIssue("PRODUCER_EVIDENCE_MISSING", "WARNING", (raw_ref,))
        )

        raw_time = record.raw_record.time_context
        time = None
        if source_type == "syslog_text" and raw_time is not None:
            references = (raw_ref,)
            if raw_time.source_ref is not None:
                references += (
                    {
                        "source_ref": raw_time.source_ref,
                        "raw_record_id": str(record.raw_record_id),
                    },
                )
            time = TimeEvidence(
                "ingestion_metadata",
                TrustedTimeContext(year=raw_time.year, utc_offset=raw_time.utc_offset),
                references,
            )
        if context.time is not None:
            try:
                supplied = trusted_time(record, source_type, context.time)
            except TimeEvidenceConflict:
                return failure(BuildStatus.EVIDENCE_CONFLICT, "TIME_EVIDENCE_CONFLICT")
            except InvalidTimeEvidence:
                return failure(BuildStatus.INVALID_INPUT, "INVALID_TIME_EVIDENCE")
            if time is not None and supplied.context != time.context:
                return failure(BuildStatus.EVIDENCE_CONFLICT, "TIME_EVIDENCE_CONFLICT")
            if time is None:
                time = supplied
        if time is None and source_type == "syslog_text":
            issues.append(
                InputEvidenceIssue("TRUSTED_SYSLOG_TIME_MISSING", "WARNING", (raw_ref,))
            )

        data = deepcopy(record.data)
        try:
            mapping_input = MappingInput.model_validate(
                {
                    "parsed_record": {"kind": record.kind.value, "data": data},
                    "source_context": {
                        **context_data,
                        **(
                            {"trusted_time_context": time.context}
                            if time is not None
                            else {}
                        ),
                    },
                    "provenance": make_provenance(context, raw_ref),
                }
            )
        except ValidationError:
            return failure(BuildStatus.INVALID_INPUT, "INVALID_MAPPING_INPUT")

        return BuildResult(
            BuildStatus.BUILT,
            mapping_input=mapping_input,
            source_evidence=SourceEvidence(
                context=mapping_input.source_context,
                provenance=mapping_input.provenance,
                attribution_refs=(),
                time=time,
                input_issues=tuple(issues),
            ),
            trace=PreparationTrace(
                SOURCE_TYPE_POLICY,
                SOURCE_TYPE_POLICY_VERSION,
                record.adaptation_reference,
                record.parser_reference,
                config_ref,
                record.evidence,
                raw_ref,
                source_binding_id=source.binding_id,
                source_received_at=source.received_at,
                input_sha256=input_digest(mapping_input),
            ),
            issues=tuple(issues),
        )
