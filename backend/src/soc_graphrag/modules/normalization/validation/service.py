"""Validate the Candidate Event and decide technical eligibility."""

from soc_graphrag.cdm_core.contracts import EventBuildStatus
from soc_graphrag.cdm_core.mapping_engine.evidence_quality import (
    EvidenceInput,
)
from soc_graphrag.cdm_core.mapping_engine.processing_decision import (
    ProcessingDecisionEngine,
)
from soc_graphrag.cdm_core.mapping_engine.toolkit_adapter import (
    ToolkitAdapter,
)

from ..event_builder.models import EventBuildResult
from .models import ValidationGateResult


class ValidationService:
    def __init__(
        self,
        toolkit: ToolkitAdapter | None = None,
        decision_engine: ProcessingDecisionEngine | None = None,
    ) -> None:
        self._toolkit = toolkit if toolkit is not None else ToolkitAdapter()
        self._decision_engine = (
            decision_engine
            if decision_engine is not None
            else ProcessingDecisionEngine()
        )

    def validate(
        self,
        built: EventBuildResult,
    ) -> ValidationGateResult:

        native = built.native

        # Do not validate a rejected or incomplete build.
        if (
            native is None
            or built.event_build_status is not EventBuildStatus.BUILT
            or native.candidate_event is None
        ):
            return ValidationGateResult(build=built)

        # Validate the original candidate without enrichment.
        toolkit_result = self._toolkit.validate(
            native,
            enrich=False,
        )

        # Reuse evidence from upstream stages.
        evidence_input = EvidenceInput(
            toolkit=toolkit_result,
            classification=built.mapping.classification,
            build=native,
            source=built.mapping.source_evidence,
        )

        # The decision engine checks technical integrity, not investigative relevance.
        decision = self._decision_engine.decide(evidence_input)

        return ValidationGateResult(
            build=built,
            decision=decision,
        )
