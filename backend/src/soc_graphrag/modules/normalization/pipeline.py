"""Run the SOC normalization stages once for a physical raw record."""

import json
from collections.abc import Callable, Mapping
from hashlib import sha256
from zoneinfo import ZoneInfo

from soc_graphrag.cdm_core.resources import RESOURCE_ROOT

from ..normalized_storage import (
    NormalizedIdentityConflict,
    NormalizedIntegrityError,
    NormalizedStorageService,
    NormalizedStorageUnavailable,
)
from ..raw_ingestion.models import RawRecord
from .decoder.models import DecodeStatus
from .decoder.service import PayloadDecoder
from .event_builder import EventBuilderService
from .mapping import MappingRegistry, MappingService
from .mapping_input import BuildContext, BuildStatus, MappingInputBuilder
from .models import (
    NormalizationEvidence,
    Outcome,
    PipelineResult,
    ProcessingIdentity,
    Stage,
)
from .parsers import ParserConfigRegistry, ParserRegistry, ParserService
from .parsers.models import ParsedRecord, ParseStatus
from .source_adapter import SourceAdapterService
from .source_adapter.registry import ProfileRegistry
from .validation import ValidationService


class NormalizationPipeline:
    def __init__(
        self,
        registry: MappingRegistry,
        storage: NormalizedStorageService,
        *,
        evidence_provider: Callable[[ParsedRecord], NormalizationEvidence | None]
        | None = None,
        validator: ValidationService | None = None,
        time_zones: Mapping[str, ZoneInfo] | None = None,
    ) -> None:
        profiles = ProfileRegistry.from_directory(RESOURCE_ROOT / "source_profiles")
        self._decoder = PayloadDecoder()
        self._adapter = SourceAdapterService(profiles)
        self._parser = ParserService(
            ParserRegistry.defaults(),
            ParserConfigRegistry.from_directory(RESOURCE_ROOT / "parser_configs"),
        )
        if self._parser.preflight():
            raise ValueError("Parser profile preflight failed")
        self._input_builder = MappingInputBuilder()
        self._mapping = MappingService(registry, time_zones=time_zones)
        self._event_builder = EventBuilderService(registry)
        self._validator = validator if validator is not None else ValidationService()
        self._storage = storage
        self._evidence_provider = evidence_provider
        self.snapshot_sha256 = sha256(
            json.dumps(
                {
                    "schema": (
                        registry.schema.version,
                        registry.schema.compile_version,
                        registry.schema.sha256,
                    ),
                    "mappings": [
                        ref.model_dump()
                        for ref in sorted(
                            registry.references, key=lambda ref: ref.mapping_id
                        )
                    ],
                },
                sort_keys=True,
                separators=(",", ":"),
            ).encode("utf-8")
        ).hexdigest()

    def process(self, raw: RawRecord, identity: ProcessingIdentity) -> PipelineResult:
        decoded = self._decoder.decode(raw)
        if decoded.status is not DecodeStatus.DECODED:
            return PipelineResult(
                Stage.DECODE,
                Outcome.FAILED,
                (decoded.error_code.value,),
                upstream=decoded,
            )
        adapted = self._adapter.adapt(decoded)
        if adapted.error_code is not None:
            return PipelineResult(
                Stage.ADAPT,
                Outcome.FAILED,
                (adapted.error_code.value,),
                upstream=adapted,
            )
        parsed = self._parser.parse(adapted)
        if parsed.status is not ParseStatus.PARSED:
            return PipelineResult(
                Stage.PARSE, Outcome.FAILED, (parsed.error_code.value,), upstream=parsed
            )

        record = parsed.parsed_record
        assert record is not None
        diagnostics = ()
        scope = (
            self._evidence_provider(record) or NormalizationEvidence()
            if self._evidence_provider is not None
            else NormalizationEvidence()
        )
        built = self._input_builder.build(
            parsed,
            BuildContext(
                processing_run_id=identity.run_id,
                processing_unit_id=identity.unit_id,
                time=scope.time,
            ),
        )
        if built.status is not BuildStatus.BUILT:
            return PipelineResult(
                Stage.BUILD_INPUT,
                Outcome.FAILED,
                (*diagnostics, *(issue.code for issue in built.issues)),
                upstream=built,
            )

        mapped = self._mapping.map(built)
        diagnostics += tuple(
            issue.code
            for issue in (*mapped.input_issues, *mapped.classification.issues)
        )
        if mapped.integration_issue:
            return PipelineResult(
                Stage.MAP,
                Outcome.FAILED,
                (*diagnostics, mapped.integration_issue.code),
                upstream=mapped,
            )
        if mapped.classification.status == "INPUT_INVALID":
            return PipelineResult(
                Stage.MAP,
                Outcome.FAILED,
                (*diagnostics, "INPUT_INVALID"),
                upstream=mapped,
            )
        execution = mapped.execution
        if execution is not None:
            diagnostics += tuple(issue.code for issue in execution.mapping_issues)
            if not execution.committable:
                return PipelineResult(
                    Stage.MAP,
                    Outcome.FAILED,
                    (*diagnostics, execution.status.value),
                    upstream=mapped,
                )

        candidate = self._event_builder.build(mapped)
        diagnostics += tuple(issue.code for issue in candidate.event_build_issues)
        if candidate.native is None or candidate.candidate_event is None:
            if mapped.classification.status in {
                "SOURCE_UNVERIFIED",
                "NO_MATCH",
                "RULE_CONFLICT",
            }:
                held = self._validator.validate(candidate)
                return PipelineResult(
                    Stage.MAP,
                    Outcome.COMPLETED,
                    (*diagnostics, mapped.classification.status),
                    held,
                )
            return PipelineResult(
                Stage.BUILD_EVENT, Outcome.FAILED, diagnostics, upstream=candidate
            )

        validated = self._validator.validate(candidate)
        if validated.decision is not None:
            diagnostics += validated.decision.decision_reason_codes
        match validated.processing_status:
            case "HOLD":
                return PipelineResult(
                    Stage.VALIDATE, Outcome.COMPLETED, diagnostics, validated
                )
            case "RETRY":
                return PipelineResult(
                    Stage.VALIDATE, Outcome.RETRY, diagnostics, validated
                )
            case "READY":
                return self._persist(validated, diagnostics)
        raise RuntimeError("Unexpected normalization decision")

    def _persist(self, validated, diagnostics: tuple[str, ...]) -> PipelineResult:
        try:
            result = self._storage.persist(validated)
        except NormalizedStorageUnavailable:
            return PipelineResult(
                Stage.PERSIST,
                Outcome.RETRY,
                (*diagnostics, "STORAGE_UNAVAILABLE"),
                validated,
            )
        except NormalizedIdentityConflict:
            return PipelineResult(
                Stage.PERSIST,
                Outcome.FAILED,
                (*diagnostics, "NORMALIZED_IDENTITY_CONFLICT"),
                validated,
            )
        except NormalizedIntegrityError:
            return PipelineResult(
                Stage.PERSIST,
                Outcome.FAILED,
                (*diagnostics, "NORMALIZED_INTEGRITY_ERROR"),
                validated,
            )
        if result.event is None:
            return PipelineResult(
                Stage.PERSIST,
                Outcome.FAILED,
                (*diagnostics, "READY_PERSISTENCE_SKIPPED"),
                validated,
                result,
            )
        return PipelineResult(
            Stage.PERSIST, Outcome.COMPLETED, diagnostics, validated, result
        )
