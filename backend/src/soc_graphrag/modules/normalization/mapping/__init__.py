"""Load and preflight the SOC mapping configuration set."""

from .registry import MappingRegistry
from .service import MappingResult, MappingService

__all__ = ["MappingRegistry", "MappingResult", "MappingService"]
