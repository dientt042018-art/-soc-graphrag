"""Deterministic, evidence-scoped Knowledge Graph identity resolution."""

from .models import (
    DeviceIdentity,
    EndpointIdentity,
    EvidenceIntegrityError,
    IPAddressIdentity,
    PolicyError,
    ResolutionContractError,
    ResolutionDecision,
    ResolutionReason,
    ResolutionResult,
)
from .policy import VerifiedPolicySnapshot, load_policy_snapshot
from .service import VerifiedPolicyContext, prepare_policy_context, resolve_entities

__all__ = [
    "DeviceIdentity",
    "EndpointIdentity",
    "EvidenceIntegrityError",
    "IPAddressIdentity",
    "PolicyError",
    "ResolutionContractError",
    "ResolutionDecision",
    "ResolutionReason",
    "ResolutionResult",
    "VerifiedPolicyContext",
    "VerifiedPolicySnapshot",
    "load_policy_snapshot",
    "prepare_policy_context",
    "resolve_entities",
]
