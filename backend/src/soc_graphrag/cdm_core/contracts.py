"""Shared types and runtime interfaces used by SOC normalization."""

from .mapping_engine.classification import ClassificationEngine, RuleIndex
from .mapping_engine.config import ConfigPreflight, PreparedMapping
from .mapping_engine.event_builder import EventBuilder as CoreEventBuilder
from .mapping_engine.event_builder import (
    EventBuildIssue,
    EventBuildProvenance,
    EventBuildStatus,
)
from .mapping_engine.event_builder import (
    EventBuildResult as CoreEventBuildResult,
)
from .mapping_engine.evidence_quality import (
    InputEvidenceIssue,
    SourceEvidence,
    TimeEvidence,
)
from .mapping_engine.mapping import MappingRuntime
from .mapping_engine.models import (
    ClassificationResult,
    ConfigurationError,
    Issue,
    MappingInput,
    MappingReference,
    TrustedTimeContext,
)
from .mapping_engine.references import ReferenceStatus, SourceReference
from .mapping_engine.reporting import MappingExecutionResult, MappingProvenance
from .schema_registry import SchemaRegistry

__all__ = [
    "CoreEventBuildResult",
    "CoreEventBuilder",
    "ClassificationEngine",
    "ClassificationResult",
    "ConfigPreflight",
    "ConfigurationError",
    "EventBuildIssue",
    "EventBuildProvenance",
    "EventBuildStatus",
    "InputEvidenceIssue",
    "Issue",
    "MappingExecutionResult",
    "MappingInput",
    "MappingProvenance",
    "MappingReference",
    "MappingRuntime",
    "PreparedMapping",
    "ReferenceStatus",
    "RuleIndex",
    "SchemaRegistry",
    "SourceEvidence",
    "SourceReference",
    "TimeEvidence",
    "TrustedTimeContext",
]
