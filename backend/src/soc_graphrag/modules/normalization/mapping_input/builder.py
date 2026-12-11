from copy import deepcopy

from pydantic import ValidationError

from soc_graphrag.cdm_core.contracts import (
    InputEvidenceIssue,
    MappingInput,
    SourceEvidence,
)

from ..parsers.models import ParseResult, ParseStatus
from .aliases import AliasConflict, Aliases
from .evidence import (
    InvalidTimeEvidence,
    TimeEvidenceConflict,
    scope_matches,
    trusted_time,
    upstream_issues,
)
from .models import BuildContext, BuildResult, BuildStatus, PreparationTrace
from .provenance import input_digest, make_provenance, make_raw_reference
from .source_context import (
    SOURCE_TYPE_POLICY,
    SOURCE_TYPE_POLICY_VERSION,
    event_type_for,
    match_channel,
)


class MappingInputBuilder:
    """Build CDM5 contracts using one parsed record and caller-supplied evidence."""

    def __init__(self) -> None:
        self._aliases = Aliases.load()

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

        channel = match_channel(record)
        if channel is None:
            return failure(
                BuildStatus.CONFIGURATION_ERROR, "SOURCE_CHANNEL_NOT_CONFIGURED"
            )
        config_ref = record.parser_config_reference
        assert config_ref is not None
        event_type = event_type_for(record, channel)
        issues = list(upstream)
        context_data = {
            "environment_id": str(source.environment_id),
            "source_id": str(source.source_id),
            "source_type": channel.source_type,
        }
        if event_type is None:
            issues.append(
                InputEvidenceIssue(
                    "EVENT_TYPE_EVIDENCE_MISSING", "INSUFFICIENT", (raw_ref,)
                )
            )
        else:
            context_data["original_event_type"] = event_type

        attribution = context.producer
        if attribution is None:
            issues.append(
                InputEvidenceIssue(
                    "PRODUCER_EVIDENCE_MISSING", "INSUFFICIENT", (raw_ref,)
                )
            )
        elif (
            not scope_matches(attribution.scope, record)
            or attribution.scope.binding_id != source.binding_id
            or attribution.producer_type != channel.producer
            or attribution.producer_type != record.producer_candidate
            or attribution.original_event_type != event_type
            or attribution.semantic_rule != record.evidence.original_event_type_rule
            or attribution.parser_config_reference != config_ref
        ):
            return failure(BuildStatus.EVIDENCE_CONFLICT, "PRODUCER_EVIDENCE_CONFLICT")
        else:
            context_data["producer_type"] = attribution.producer_type

        time = None
        if context.time is not None:
            try:
                time = trusted_time(record, channel.source_type, context.time)
            except TimeEvidenceConflict:
                return failure(BuildStatus.EVIDENCE_CONFLICT, "TIME_EVIDENCE_CONFLICT")
            except InvalidTimeEvidence:
                return failure(BuildStatus.INVALID_INPUT, "INVALID_TIME_EVIDENCE")
        elif channel.source_type == "syslog_text":
            issues.append(
                InputEvidenceIssue(
                    "TRUSTED_SYSLOG_TIME_MISSING", "INSUFFICIENT", (raw_ref,)
                )
            )

        data = deepcopy(record.data)
        alias_reference = None
        aliases = ()
        if channel.source_type == "gathered_facts_json":
            if not self._aliases.applies(record):
                return failure(
                    BuildStatus.CONFIGURATION_ERROR, "ANSIBLE_ALIAS_SCOPE_MISMATCH"
                )
            try:
                aliases = self._aliases.apply(data, raw_ref)
            except AliasConflict:
                return failure(
                    BuildStatus.EVIDENCE_CONFLICT, "ANSIBLE_FACT_ALIAS_CONFLICT"
                )
            alias_reference = self._aliases.reference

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
                attribution_refs=attribution.references
                if attribution is not None
                else (),
                time=time,
                input_issues=tuple(issues),
            ),
            trace=PreparationTrace(
                SOURCE_TYPE_POLICY,
                SOURCE_TYPE_POLICY_VERSION,
                record.profile_reference,
                record.parser_reference,
                config_ref,
                record.evidence,
                raw_ref,
                source_binding_id=source.binding_id,
                source_received_at=source.received_at,
                input_sha256=input_digest(mapping_input),
                producer_attestation=attribution,
                aliases=aliases,
                alias_reference=alias_reference,
            ),
            issues=tuple(issues),
        )
