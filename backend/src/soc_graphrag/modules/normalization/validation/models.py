"""SOC handoff for validation and processing decisions."""

from dataclasses import dataclass, field

from soc_graphrag.cdm_core.mapping_engine.evidence_quality import (
    EvidenceQualityStatus,
)
from soc_graphrag.cdm_core.mapping_engine.processing_decision import (
    ProcessingDecisionResult,
    ProcessingStatus,
)
from soc_graphrag.cdm_core.mapping_engine.toolkit_reports import (
    SchemaValidationStatus,
)

from ..event_builder.models import EventBuildResult


@dataclass(frozen=True, slots=True)
class ValidationGateResult:
    build: EventBuildResult = field(repr=False)
    decision: ProcessingDecisionResult | None = field(default=None, repr=False)

    @property
    def processing_status(self) -> ProcessingStatus:
        if self.decision is None:
            return ProcessingStatus.HOLD
        return self.decision.processing_status

    @property
    def schema_validation_status(self) -> SchemaValidationStatus:
        if self.decision is None:
            return SchemaValidationStatus.NOT_RUN
        return self.decision.schema_validation_status

    @property
    def evidence_quality_status(self) -> EvidenceQualityStatus:
        if self.decision is None:
            return EvidenceQualityStatus.NOT_ASSESSED
        return self.decision.evidence_quality_status

    @property
    def eligible_for_normalized_storage(self) -> bool:
        return (
            self.decision is not None and self.decision.eligible_for_normalized_storage
        )

    @property
    def eligible_for_primary_knowledge_graph(self) -> bool:
        return (
            self.decision is not None
            and self.decision.eligible_for_primary_knowledge_graph
        )
