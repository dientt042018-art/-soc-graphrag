"""Index prepared mappings and select one for a validated event envelope."""

from collections.abc import Iterable

from pydantic import ValidationError

from .config import PreparedMapping
from .models import (
    ClassificationResult,
    ConfigurationError,
    Issue,
    MappingInput,
    MappingReference,
)


class RuleIndex:
    def __init__(self, mappings: Iterable[PreparedMapping]):
        groups = {}
        active = {}
        for mapping in sorted(
            mappings,
            key=lambda item: (
                item.reference.mapping_id,
                item.reference.mapping_version,
            ),
        ):
            reference = mapping.reference
            mapping_id = reference.mapping_id
            if mapping_id in active:
                previous = active[mapping_id].reference
                if previous.mapping_version != reference.mapping_version:
                    raise ConfigurationError(
                        "MULTIPLE_ACTIVE_VERSIONS",
                        mapping_id,
                        f"Both {previous.mapping_version} and {reference.mapping_version} are active",
                    )
                raise ConfigurationError(
                    "DUPLICATE_MAPPING_ID",
                    mapping_id,
                    "Mapping is registered more than once",
                )
            active[mapping_id] = mapping
            groups.setdefault(
                (mapping.producer_type, mapping.original_event_type), []
            ).append(mapping)
        self._groups = {key: tuple(mappings) for key, mappings in groups.items()}
        self._by_id = active

    def candidates(
        self, producer_type: str, original_event_type: str
    ) -> tuple[PreparedMapping, ...]:
        return self._groups.get((producer_type, original_event_type), ())

    def get_prepared(self, reference: MappingReference) -> PreparedMapping | None:
        """Retrieve the mapping only if the reference matches the indexed configuration."""
        mapping = self._by_id.get(reference.mapping_id)
        if mapping is None:
            return None
        if mapping.reference == reference:
            return mapping
        try:
            return mapping if reference in mapping.references else None
        except ValueError:
            return None


class ClassificationEngine:
    def __init__(self, index: RuleIndex):
        self.index = index

    def classify(self, envelope: dict) -> ClassificationResult:
        try:
            event = MappingInput.model_validate(envelope)
        except ValidationError as error:
            return ClassificationResult(
                status="INPUT_INVALID",
                decision_reason="The event envelope violates the input contract",
                issues=tuple(
                    Issue(
                        code="INVALID_ENVELOPE",
                        location=".".join(map(str, item["loc"])) or "envelope",
                        message=item["msg"],
                    )
                    for item in error.errors(include_input=False, include_url=False)
                ),
            )

        context = event.source_context
        producer, event_type = context.producer_type, context.original_event_type
        if producer is None or event_type is None:
            return ClassificationResult(
                status="SOURCE_UNVERIFIED",
                producer_type=producer,
                original_event_type=event_type,
                decision_reason="Declared producer_type and original_event_type are needed",
            )
        candidates = self.index.candidates(producer, event_type)
        candidate_ids = tuple(mapping.reference.mapping_id for mapping in candidates)
        # Legacy match.when remains in pinned mapping configurations, but
        # payload conditions no longer choose a mapping.
        matched = candidates
        details = {
            "producer_type": producer,
            "original_event_type": event_type,
            "candidate_mapping_ids": candidate_ids,
            "matched_mapping_ids": candidate_ids,
        }
        if not matched:
            return ClassificationResult(
                status="NO_MATCH",
                decision_reason="No mappings for this producer and event type",
                **details,
            )
        if len(matched) > 1:
            return ClassificationResult(
                status="RULE_CONFLICT",
                decision_reason="Multiple mappings matched and P0 has no priority policy",
                issues=tuple(
                    warning for mapping in matched for warning in mapping.warnings
                ),
                **details,
            )
        selected = matched[0]
        try:
            reference = selected.select_reference(event)
        except ConfigurationError as error:
            return ClassificationResult(
                status="INPUT_INVALID",
                decision_reason="Cannot resolve configured activity",
                issues=(error.issue,),
                **details,
            )
        return ClassificationResult(
            status="CLASSIFIED",
            selected_mapping_ref=reference,
            mapping_version=selected.reference.mapping_version,
            decision_reason="Exactly one mapping matched",
            issues=selected.warnings,
            **details,
        )
