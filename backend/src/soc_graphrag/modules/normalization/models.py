"""Per-record normalization context and outcome."""

from dataclasses import dataclass, field
from enum import StrEnum

from ..normalized_storage import PersistenceResult
from .mapping_input.models import ProducerAttestation, TemporalAttestation
from .validation import ValidationGateResult


class Stage(StrEnum):
    CLAIM = "CLAIM"
    READ = "READ"
    DECODE = "DECODE"
    ADAPT = "ADAPT"
    PARSE = "PARSE"
    BUILD_INPUT = "BUILD_INPUT"
    MAP = "MAP"
    BUILD_EVENT = "BUILD_EVENT"
    VALIDATE = "VALIDATE"
    PERSIST = "PERSIST"
    RECOVER = "RECOVER"


class Outcome(StrEnum):
    COMPLETED = "COMPLETED"
    RETRY = "RETRY"
    FAILED = "FAILED"


@dataclass(frozen=True, slots=True)
class ProcessingIdentity:
    run_id: str
    unit_id: str


@dataclass(frozen=True, slots=True)
class NormalizationEvidence:
    producer: ProducerAttestation | None = field(default=None, repr=False)
    time: TemporalAttestation | None = field(default=None, repr=False)


@dataclass(frozen=True, slots=True)
class PipelineResult:
    stage: Stage
    outcome: Outcome
    diagnostics: tuple[str, ...] = ()
    validation: ValidationGateResult | None = field(default=None, repr=False)
    persistence: PersistenceResult | None = field(default=None, repr=False)
    upstream: object | None = field(default=None, repr=False)

    @property
    def quality_decision(self) -> str:
        if self.validation is None:
            return "NOT_EVALUATED"
        return self.validation.processing_status.value
