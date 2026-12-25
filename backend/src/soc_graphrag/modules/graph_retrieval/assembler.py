"""Conflict-checked accumulation of verified bundle rows."""

from copy import deepcopy
from json import dumps

from soc_graphrag.modules.graph_retrieval.retrieval import EvidenceBundle

from .models import EvidenceRef, InvestigationEvidenceSet


class EvidenceConflict(ValueError):
    pass


def _observation_key(row: dict) -> str:
    observation = row["observation"]
    # A graph occurrence is selected by the mapping field path and its role.
    parts = [row["record_id"], observation["role"], observation["field_path"]]
    if observation["role"] == "FIELD_DIAGNOSTIC":
        parts.append(observation["reason"])
    return dumps(
        parts,
        ensure_ascii=False,
        separators=(",", ":"),
    )


class EvidenceAssembler:
    def __init__(self):
        self._store = InvestigationEvidenceSet()

    def add(
        self, bundle: EvidenceBundle, step_id: str, *, include_aggregate: bool = False
    ) -> tuple[EvidenceRef, ...]:
        data = bundle.data
        sections = [
            ("events", [(r["props"]["record_id"], r) for r in data["events"]]),
            ("entities", [(r["props"]["entity_id"], r) for r in data["entities"]]),
            (
                "relationships",
                [(r["props"]["rel_id"], r) for r in data["relationships"]],
            ),
            ("observations", [(_observation_key(r), r) for r in data["observations"]]),
            (
                "correlations",
                [
                    (f"{r['rule']}:{r['seed_record_id']}:{r['matched_record_id']}", r)
                    for r in data["correlations"]
                ],
            ),
            (
                "normalized",
                [(data["normalized"]["record_id"], data["normalized"])]
                if data["normalized"]
                else [],
            ),
            ("provenance", list(bundle.provenance.items())),
            (
                "aggregations",
                [(step_id, data["aggregate"])] if include_aggregate else [],
            ),
        ]
        pending = {}
        for kind, rows in sections:
            store = getattr(self._store, kind)
            for key, row in rows:
                existing = pending.get((kind, key), store.get(key))
                if existing is not None and existing != row:
                    raise EvidenceConflict(kind)
                pending[kind, key] = row
        for (kind, key), row in pending.items():
            getattr(self._store, kind)[key] = deepcopy(row)
        return tuple(EvidenceRef(kind=kind, key=key) for kind, key in pending)

    def observation_entity_seeds(self, refs, source_role):
        """Select only verified relationship endpoints in this upstream result."""
        entity_ids = {ref.key for ref in refs if ref.kind == "entities"}
        selected = set()
        for ref in refs:
            if ref.kind == "relationships":
                row = self._store.relationships[ref.key]
                if row["type"] == source_role:
                    selected.add(row["entity_id"])
        return [self._store.entities[key]["props"] for key in sorted(selected & entity_ids)]

    def correlation_event_seeds(self, refs):
        """Select matched endpoints only from this upstream step's verified evidence."""
        event_ids = {ref.key for ref in refs if ref.kind == "events"}
        selected = {
            self._store.correlations[ref.key]["matched_record_id"]
            for ref in refs if ref.kind == "correlations"
        }
        return [self._store.events[key]["props"] for key in sorted(selected & event_ids)]

    def aggregate_entity_seeds(self, refs):
        selected = {}
        for ref in refs:
            if ref.kind == "aggregations":
                for group in self._store.aggregations[ref.key]["groups"]:
                    for seed in group["entity_seeds"]:
                        key = seed["entity_id"]
                        if key in selected and selected[key] != seed:
                            raise EvidenceConflict("aggregate entity seed")
                        selected[key] = seed
        return [selected[k] for k in sorted(selected)]

    def props(self, ref: EvidenceRef) -> dict:
        return getattr(self._store, ref.kind)[ref.key]["props"]

    def result(self) -> InvestigationEvidenceSet:
        return self._store.model_copy(deep=True)
