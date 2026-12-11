"""Configuration, classification, mapping, and Candidate Event assembly."""

from .classification import ClassificationEngine, RuleIndex
from .config import ConfigLimits, ConfigPreflight, PreparedMapping, load_config
from .event_builder import EventBuilder, EventBuildResult, EventBuildStatus
from .mapping import MappingRuntime
from .models import ClassificationResult, ConfigurationError, MappingInput
from .reporting import MappingExecutionResult, MappingStatus
from .toolkit_adapter import ToolkitAdapter, ToolkitProcessingResult
from .toolkit_reports import SchemaValidationStatus

__all__ = [
    "ClassificationEngine",
    "ClassificationResult",
    "ConfigLimits",
    "ConfigPreflight",
    "ConfigurationError",
    "EventBuilder",
    "EventBuildResult",
    "EventBuildStatus",
    "MappingExecutionResult",
    "MappingInput",
    "MappingRuntime",
    "MappingStatus",
    "PreparedMapping",
    "RuleIndex",
    "SchemaValidationStatus",
    "ToolkitAdapter",
    "ToolkitProcessingResult",
    "load_config",
]
