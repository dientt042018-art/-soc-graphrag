"""Project one eligible normalized event through the existing pure stages."""

from collections.abc import Callable
from uuid import UUID

from neo4j import ManagedTransaction

from ...normalized_storage.models import GraphHandoffItem
from ...raw_ingestion.models import RawRecord
from ..extraction import ExtractionStatus, extract_entities
from ..extraction.models import DiagnosticCode
from ..resolution import (
    EvidenceIntegrityError,
    ResolutionContractError,
    VerifiedPolicySnapshot,
    prepare_policy_context,
)
from ..resolution.service import _resolve_verified_extraction
from .builder import _build_verified_projection
from .models import (
    ProjectionContractError,
    ProjectionIntegrityError,
    ProjectionResult,
    ProjectionUnit,
)
from .repository import GraphProjectionRepository


class GraphProjectionService:
    def __init__(self, repository: GraphProjectionRepository) -> None:
        self.repository = repository

    def prepare(
        self,
        handoff: GraphHandoffItem,
        snapshot: VerifiedPolicySnapshot,
        read_raw: Callable[[UUID], RawRecord | None],
    ) -> ProjectionUnit | ProjectionResult:
        extracted = extract_entities(handoff)
        if extracted.status is ExtractionStatus.INVALID_INPUT:
            if any(
                issue.code
                in (
                    DiagnosticCode.INVALID_PROVENANCE,
                    DiagnosticCode.PAYLOAD_DIGEST_MISMATCH,
                )
                for issue in extracted.diagnostics
            ):
                raise ProjectionIntegrityError("Invalid normalized handoff integrity")
            raise ProjectionContractError("Invalid normalized handoff for projection")
        try:
            context = prepare_policy_context(handoff, snapshot, read_raw)
            resolved = _resolve_verified_extraction(handoff, extracted, context)
            unit = _build_verified_projection(handoff, extracted, resolved)
        except EvidenceIntegrityError as exc:
            raise ProjectionIntegrityError(str(exc)) from None
        except ResolutionContractError as exc:
            raise ProjectionContractError(str(exc)) from None
        return unit

    def apply(
        self,
        unit: ProjectionUnit,
        snapshot: VerifiedPolicySnapshot,
        *,
        expected_current_fingerprint: str | None = None,
        check_target: Callable[[ManagedTransaction], None] | None = None,
    ) -> ProjectionResult:
        return self.repository.write(
            unit,
            expected_current_fingerprint=expected_current_fingerprint,
            snapshot=snapshot,
            check_target=check_target,
        )

    def project(
        self,
        handoff: GraphHandoffItem,
        snapshot: VerifiedPolicySnapshot,
        read_raw: Callable[[UUID], RawRecord | None],
        *,
        expected_current_fingerprint: str | None = None,
    ) -> ProjectionResult:
        unit = self.prepare(handoff, snapshot, read_raw)
        if isinstance(unit, ProjectionResult):
            return unit
        return self.apply(
            unit, snapshot, expected_current_fingerprint=expected_current_fingerprint
        )
