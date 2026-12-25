"""Validate a bundle against its pinned runtime, typed request and authority."""

from collections.abc import Mapping
from datetime import datetime
from hashlib import sha256
from math import isfinite

from soc_graphrag.modules.graph_retrieval.graph import (
    GROUP_FIELDS,
    EventFilter,
    matches_event_properties,
)
from soc_graphrag.modules.graph_retrieval.models import CorrelateEventParameters
from soc_graphrag.modules.graph_retrieval.retrieval import (
    VERSION,
    AggregateEvents,
    CorrelateEvent,
    EvidenceBundle,
    ExpandEntity,
    FindEntities,
    FindEvents,
    GetEvent,
    InspectEvidence,
    Request,
    RetrievalStatus,
    request_fields,
)
from soc_graphrag.modules.graphrag.query_models import TrustedContext
from soc_graphrag.modules.graphrag.validator import RULE_SEEDS
from soc_graphrag.modules.knowledge_graph import schema_v21 as schema

PAGED = (FindEvents, FindEntities, ExpandEntity)
_ROW_KEYS = {"events", "entities", "relationships", "observations", "correlations"}
_CONTEXT_KEYS = {"environment_id", "target_id", "database_id", "policy_sha256"}
_CONTEXT_ROLES = {"EVIDENCE_OCCURRENCE", "DNS_ANSWER_OCCURRENCE", "FIELD_DIAGNOSTIC"}


class InvalidEvidence(ValueError):
    pass


def require(ok: bool, code: str):
    if not ok:
        raise InvalidEvidence(code)


def event_scopes(props: dict) -> set[str]:
    return {props[k] for k in schema.REPLAY_FIELDS if k in props}


def source_allowed(context: TrustedContext, source: str) -> bool:
    if context.selected_source_id is not None:
        return source == str(context.selected_source_id)
    return context.allow_all_sources or source in {
        str(i) for i in context.allowed_source_ids
    }


def scopes_allowed(context: TrustedContext) -> frozenset[str]:
    return (
        frozenset((context.selected_scope,))
        if context.selected_scope
        else frozenset(context.allowed_scopes)
    )


def event_allowed(context: TrustedContext, props: dict) -> bool:
    scopes = scopes_allowed(context)
    return (
        props["environment_id"] == str(context.environment_id)
        and source_allowed(context, props["source_id"])
        and (not scopes or not scopes.isdisjoint(event_scopes(props)))
    )


def matches_event(props: dict, f: EventFilter) -> bool:
    for key in ("class_uid", "source_event_type", "source_id", "status_id"):
        value = getattr(f, key)
        if value is not None and props.get(key) != value:
            return False
    time = props.get("record_time_ms")
    scopes = event_scopes(props)
    return (
        (not f.source_ids or props.get("source_id") in f.source_ids)
        and (f.scope is None or f.scope in scopes)
        and (not f.scopes or not scopes.isdisjoint(f.scopes))
        and (f.start_ms is None or (type(time) is int and f.start_ms <= time))
        and (f.end_ms is None or (type(time) is int and time <= f.end_ms))
        and (f.observed_ip is None or f.observed_ip in props.get("observed_ips", ()))
        and matches_event_properties(props, f)
        and (
            f.observed_account is None
            or f.observed_account in props.get("observed_account_labels", ())
        )
    )


def check_target(pin: Mapping, context: TrustedContext):
    require(
        set(pin) == _CONTEXT_KEYS
        and pin["environment_id"] == str(context.environment_id)
        and pin["target_id"] == str(context.graph_target_id)
        and isinstance(pin["database_id"], str)
        and bool(pin["database_id"]),
        "TARGET_CONTEXT_MISMATCH",
    )
    schema.digest(pin["policy_sha256"])


def _event(row, pin, context):
    props = row["props"]
    decoded = props.copy()
    if "record_time" in decoded:
        decoded["record_time"] = datetime.fromisoformat(decoded["record_time"])
    schema.validate_event(row["labels"], decoded)
    require(event_allowed(context, props), "EVENT_OUTSIDE_AUTHORITY")
    require(
        set(pin)
        == {
            "record_id",
            "source_id",
            "environment_id",
            "payload_sha256",
            "projection_fingerprint",
            "normalized_lineage_sha256",
            "mapping_id",
            "mapping_version",
            "mapping_sha256",
            "scope_status",
            "raw_references",
        },
        "INVALID_PROVENANCE_FIELDS",
    )
    require(
        all(props[k] == pin[k] for k in pin if k != "raw_references"),
        "EVENT_PROVENANCE_MISMATCH",
    )
    schema.digest(props["projection_fingerprint"])
    schema.digest(props["normalized_lineage_sha256"])
    refs = pin["raw_references"]
    require(isinstance(refs, list) and bool(refs), "MISSING_RAW_REFERENCE_PINS")
    for ordinal, ref in enumerate(refs):
        require(
            set(ref) == {"ordinal", "raw_record_id", "payload_sha256"},
            "INVALID_RAW_REFERENCE_FIELDS",
        )
        require(
            type(ref["ordinal"]) is int and ref["ordinal"] == ordinal,
            "RAW_REFERENCE_ORDER_MISMATCH",
        )
        schema.canonical_uuid(ref["raw_record_id"], 4)
        schema.digest(ref["payload_sha256"])
    require(
        len({ref["raw_record_id"] for ref in refs}) == len(refs),
        "DUPLICATE_RAW_REFERENCE",
    )
    require(
        "observations_json" not in props and "raw_reference_pins" not in props,
        "UNEXPECTED_EVENT_PAYLOAD",
    )


def _aggregate(b, req, context):
    agg = b.data["aggregate"]
    require(
        isinstance(agg, dict)
        and agg.get("complete") is True
        and b.metadata["complete"] is True
        and agg.get("group_by") == req.group_by,
        "INVALID_EXACT_AGGREGATE",
    )
    count, groups = agg["count"], agg["groups"]
    require(
        type(count) is int
        and 0 <= count <= req.max_events
        and isinstance(groups, list)
        and all(
            isinstance(group, dict) and {"value", "count"} <= group.keys()
            and (group["value"] is None or type(group["value"]) in (str, int))
            for group in groups
        ),
        "INVALID_EXACT_AGGREGATE",
    )
    require(
        b.status == (RetrievalStatus.FOUND if count else RetrievalStatus.EMPTY),
        "AGGREGATE_STATUS_MISMATCH",
    )
    if req.include_entity_seeds:
        require(req.group_by in {"entity_id", "entity_value"}, "INVALID_AGGREGATE_SEED_TARGET")
        seen_seeds = {}
        scopes = scopes_allowed(context)
        for group in groups:
            seeds = group.get("entity_seeds")
            require(isinstance(seeds, list) and bool(seeds) == (group["value"] is not None), "INVALID_AGGREGATE_SEEDS")
            ids = set()
            for seed in seeds:
                require(isinstance(seed, dict) and set(seed) == {"entity_id", "entity_type", "identity_scope", "environment_id", "identity_value"}, "INVALID_AGGREGATE_SEED")
                eid = seed["entity_id"]
                schema.digest(eid)
                scope = seed["identity_scope"]
                require(isinstance(scope, str) and bool(scope) and seed["environment_id"] == str(context.environment_id)
                        and (not scopes or scope in scopes)
                        and (req.filters.scope is None or scope == req.filters.scope)
                        and (not req.filters.scopes or scope in req.filters.scopes)
                        and seed["entity_type"] == req.group_entity_type
                        and seed["entity_type"] in schema.RELATIONSHIP_TARGETS[req.group_role]
                        and seed["entity_id" if req.group_by == "entity_id" else "identity_value"] == group["value"]
                        and eid not in ids and eid not in seen_seeds, "INVALID_AGGREGATE_SEED")
                ids.add(eid)
                seen_seeds[eid] = seed
            require(req.group_by != "entity_id" or len(ids) <= 1, "INVALID_AGGREGATE_SEED_COUNT")
    else:
        require(all("entity_seeds" not in g for g in groups), "UNEXPECTED_AGGREGATE_SEEDS")
    extended = (
        req.operation != "COUNT" or req.field is not None
        or req.group_by is not None and req.group_by not in GROUP_FIELDS
        or req.group_limit is not None or req.group_order != "KEY_ASC"
    )
    if extended:
        require(
            all(agg.get(key) == getattr(req, key) for key in (
                "operation", "field", "metric_role", "group_role", "metric_entity_type", "group_entity_type"
            )),
            "AGGREGATE_METRIC_MISMATCH",
        )
        metrics = [agg.get("metric_value"), *(g.get("metric_value") for g in groups)]
        require(
            ("metric_value" in agg and all("metric_value" in g for g in groups))
            and all(
                type(value) is int and value >= 0
                if req.operation in ("COUNT", "COUNT_DISTINCT")
                else value is None or type(value) is int
                or (type(value) is float and isfinite(value))
                for value in metrics
            ),
            "INVALID_AGGREGATE_METRIC",
        )
        group_count = agg.get("group_count")
        require(
            type(group_count) is int and group_count >= len(groups)
            and len(groups) == min(group_count, req.group_limit or group_count)
            and agg.get("groups_truncated") is (len(groups) < group_count)
            and (req.group_by is not None or group_count == 0),
            "INVALID_AGGREGATE_GROUP_LIMIT",
        )
        if req.group_by is not None:
            require(
                all(type(g["count"]) is int and 0 < g["count"] <= count for g in groups)
                and len({g["value"] for g in groups}) == len(groups)
                and (req.group_role is not None or
                     (sum(g["count"] for g in groups) <= count and
                      (agg["groups_truncated"] or sum(g["count"] for g in groups) == count))),
                "INVALID_AGGREGATE_GROUPS",
            )
        return
    if req.group_by is None:
        require(not groups, "UNEXPECTED_AGGREGATE_GROUPS")
        return
    require(
        all(type(g["count"]) is int and g["count"] > 0 for g in groups)
        and len({g["value"] for g in groups}) == len(groups)
        and sum(g["count"] for g in groups) == count,
        "INVALID_AGGREGATE_GROUPS",
    )


def _correlation(b, req, params, events):
    meta = b.metadata
    outcomes = meta["candidate_outcomes"]
    require(
        isinstance(outcomes, dict)
        and all(type(n) is int and n >= 0 for n in outcomes.values())
        and not (b.metadata["complete"] and outcomes.get("INSUFFICIENT", 0)),
        "CORRELATION_CANDIDATE_COVERAGE_MISMATCH",
    )
    require(
        meta.get("correlation_rule") == req.rule
        and meta.get("causal_proof") is False
        and req.record_id in events,
        "CORRELATION_SEED_MISMATCH",
    )
    seed = events[req.record_id]
    require(
        seed["source_event_type"] == RULE_SEEDS[req.rule]
        and matches_event(seed, params.seed_filter)
        and seed["scope_status"] == "VERIFIED_REPLAY_SCOPE"
        and all(seed.get(f) for f in params.seed_scope_fields),
        "CORRELATION_SEED_SCOPE_MISMATCH",
    )
    matched = set()
    for row in b.data["correlations"]:
        rid = row["matched_record_id"]
        allowed = (
            {"user_auth", "user_acct", "user_start"}
            if req.rule == "EC.03-O"
            else {"flow"}
        )
        outcome = (
            "OBSERVATION_CANDIDATE" if req.rule == "EC.03-O" else "IDENTIFIER_MATCH_MS"
        )
        require(
            row["seed_record_id"] == req.record_id
            and row["rule"] == req.rule
            and rid != req.record_id
            and rid not in matched
            and row["outcome"] == outcome
            and row["physical_edge"] is False
            and row["rule_version"] == meta["rule_version"],
            "INVALID_COMPUTED_CORRELATION",
        )
        other = events[rid]
        require(
            other["scope_status"] == "VERIFIED_REPLAY_SCOPE"
            and other["source_event_type"] in allowed
            and all(other.get(f) == seed[f] for f in params.seed_scope_fields),
            "CORRELATION_ENDPOINT_SCOPE_MISMATCH",
        )
        matched.add(rid)
    require(events.keys() == matched | {req.record_id}, "UNEXPECTED_CORRELATION_EVENTS")
    require(
        (
            bool(matched)
            and meta["correlation_status"] == "MATCHES"
            and b.status != RetrievalStatus.EMPTY
        )
        or (
            not matched
            and meta["correlation_status"] == "NO_MATCH_IN_RETRIEVED_CANDIDATES"
            and b.status != RetrievalStatus.FOUND
        ),
        "CORRELATION_STATUS_MISMATCH",
    )


def validate_bundle(
    b: EvidenceBundle,
    req: Request,
    pin: Mapping,
    context: TrustedContext,
    *,
    correlation=None,
):
    try:
        _validate_bundle(b, req, pin, context, correlation)
    except (KeyError, AttributeError, ValueError, TypeError, OverflowError) as exc:
        if isinstance(exc, InvalidEvidence):
            raise
        raise InvalidEvidence("INVALID_BUNDLE_STRUCTURE") from None


def _validate_bundle(
    b, req, pin, context, correlation: CorrelateEventParameters | None
):
    require(
        type(b) is EvidenceBundle
        and b.version == VERSION
        and type(b.status) is RetrievalStatus
        and b.operation == type(req).__name__,
        "BUNDLE_CONTRACT_MISMATCH",
    )
    require(b.context == pin, "BUNDLE_TARGET_MISMATCH")
    require(
        b.request == request_fields(req)
        or (
            b.status == RetrievalStatus.UNAVAILABLE
            and b.metadata.get("reason") == "BUNDLE_BYTES_LIMIT"
            and b.request == {}
        ),
        "BUNDLE_REQUEST_MISMATCH",
    )
    data, meta = b.data, b.metadata
    require(
        set(data) == _ROW_KEYS | {"normalized", "aggregate", "raw"}
        and data["raw"] is None
        and all(isinstance(data[k], list) for k in _ROW_KEYS),
        "UNEXPECTED_BUNDLE_PAYLOAD",
    )
    require(
        type(meta.get("complete")) is bool
        and meta.get("session_snapshot") is False
        and meta.get("causal_proof") is False
        and isinstance(b.provenance, dict),
        "INVALID_BUNDLE_METADATA",
    )
    detail = isinstance(req, (GetEvent, InspectEvidence))
    require(
        detail or (not data["observations"] and not data["relationships"]),
        "UNEXPECTED_EVENT_DETAIL",
    )
    require(
        isinstance(req, CorrelateEvent) or not data["correlations"],
        "UNEXPECTED_CORRELATIONS",
    )
    require(
        isinstance(req, AggregateEvents) or data["aggregate"] is None,
        "UNEXPECTED_AGGREGATE",
    )
    require(
        isinstance(req, InspectEvidence) or data["normalized"] is None,
        "UNEXPECTED_NORMALIZED_PAYLOAD",
    )

    events = {r["props"]["record_id"]: r["props"] for r in data["events"]}
    entities = {r["props"]["entity_id"]: r["props"] for r in data["entities"]}
    require(
        len(events) == len(data["events"])
        and len(entities) == len(data["entities"])
        and events.keys() == b.provenance.keys(),
        "DUPLICATE_OR_UNPINNED_EVIDENCE",
    )
    for r in data["events"]:
        _event(r, b.provenance[r["props"]["record_id"]], context)
    for r in data["entities"]:
        props = r["props"]
        schema.validate_entity(r["labels"], props)
        scopes = scopes_allowed(context)
        require(
            props["environment_id"] == str(context.environment_id)
            and props["identity_semantics"] == "OBSERVED_LABEL"
            and (not scopes or props["identity_scope"] in scopes),
            "ENTITY_OUTSIDE_AUTHORITY",
        )
    next_offset = meta.get("next_offset")
    if b.status in (RetrievalStatus.ERROR, RetrievalStatus.UNAVAILABLE):
        require(
            not meta["complete"]
            and next_offset is None
            and not entities
            and not data["aggregate"]
            and not data["normalized"]
            and not data["observations"]
            and not data["relationships"]
            and not data["correlations"],
            "UNEXPECTED_EVIDENCE_ON_ERROR",
        )
        if events:
            require(
                isinstance(req, CorrelateEvent)
                and events.keys() == {req.record_id}
                and meta.get("correlation_status") == "INSUFFICIENT_SEED"
                and matches_event(events[req.record_id], correlation.seed_filter),
                "INVALID_UNAVAILABLE_SEED",
            )
        return

    require(
        not meta["complete"]
        or b.status in (RetrievalStatus.FOUND, RetrievalStatus.EMPTY),
        "INCONSISTENT_COMPLETENESS",
    )
    if isinstance(req, PAGED):
        count = len(entities) if isinstance(req, FindEntities) else len(events)
        require(
            type(meta.get("offset")) is int
            and meta["offset"] == req.offset
            and type(meta.get("returned_count")) is int
            and meta["returned_count"] == count <= req.limit,
            "INVALID_PAGE_METADATA",
        )
        if next_offset is not None:
            require(
                type(next_offset) is int
                and next_offset == req.offset + req.limit
                and count == req.limit
                and b.status == RetrievalStatus.PARTIAL
                and meta.get("page_exhausted") is False,
                "INVALID_PAGE_CONTINUATION",
            )
        else:
            require(
                meta.get("page_exhausted") is True
                and meta["complete"] is (req.offset == 0)
                and b.status
                == (RetrievalStatus.FOUND if count else RetrievalStatus.EMPTY),
                "INVALID_PAGE_END",
            )
    else:
        require(next_offset is None, "UNEXPECTED_PAGE_CONTINUATION")

    if isinstance(req, FindEntities):
        require(
            not events
            and all(
                e["entity_type"] == req.entity_type
                and (req.value is None or e["identity_value"] == req.value)
                and (req.scope is None or e["identity_scope"] == req.scope)
                for e in entities.values()
            ),
            "FIND_ENTITIES_FILTER_MISMATCH",
        )
    elif isinstance(req, (FindEvents, ExpandEntity, AggregateEvents)):
        seed = getattr(req, "entity_id", None)
        require(
            entities.keys() == ({seed} if seed else set())
            and all(matches_event(p, req.filters) for p in events.values()),
            "EVENT_FILTER_OR_SEED_MISMATCH",
        )
        if isinstance(req, ExpandEntity) and req.seed_scope is not None:
            require(
                entities[seed]["identity_scope"] == req.seed_scope
                and all(req.seed_scope in event_scopes(p) for p in events.values()),
                "ENTITY_SEED_SCOPE_MISMATCH",
            )
        if isinstance(req, AggregateEvents):
            require(not events, "UNEXPECTED_AGGREGATE_EVENTS")
            _aggregate(b, req, context)
    elif isinstance(req, CorrelateEvent):
        require(
            not entities and correlation is not None, "INVALID_CORRELATION_TEMPLATE"
        )
        _correlation(b, req, correlation, events)
    else:
        require(
            b.status == RetrievalStatus.FOUND
            and meta["complete"]
            and events.keys() == {req.record_id},
            "EVENT_DETAIL_ID_MISMATCH",
        )
        selection = req.observations if isinstance(req, GetEvent) else None
        if selection is not None:
            event = events[req.record_id]
            allowed = scopes_allowed(context)
            require(
                not entities
                and not data["relationships"]
                and bool(data["observations"])
                and meta.get("observation_scope") == selection.scope
                and meta.get("coverage") == "RESOLVED_OBSERVATIONS_IN_REQUESTED_SCOPE"
                and (not allowed or selection.scope in allowed)
                and selection.scope in event_scopes(event)
                and event["scope_status"] == "VERIFIED_REPLAY_SCOPE"
                and event["source_id"] == selection.source_id
                and event["projection_fingerprint"] == selection.projection_fingerprint,
                "SCOPED_OBSERVATION_AUTHORITY_MISMATCH",
            )
        for r in data["relationships"]:
            schema.validate_relationship(
                r["type"], events[r["record_id"]], entities[r["entity_id"]], r["props"]
            )
        require(
            entities.keys() == {r["entity_id"] for r in data["relationships"]},
            "UNLINKED_DETAIL_ENTITY",
        )
        for row in data["observations"]:
            obs = row["observation"]
            require(
                row["record_id"] == req.record_id
                and (
                    obs["role"] in schema.RELATIONSHIP_TARGETS
                    or obs["role"] in _CONTEXT_ROLES
                )
                and isinstance(obs["field_path"], str)
                and bool(obs["field_path"]),
                "INVALID_OBSERVATION",
            )
            if selection is not None:
                schema.digest(obs["entity_id"])
                require(
                    obs["identity_status"] == "RESOLVED_OBSERVED_LABEL"
                    and obs["rel_id"]
                    == schema.relationship_id(
                        req.record_id, obs["role"], obs["field_path"], obs["entity_id"]
                    ),
                    "INVALID_SCOPED_OBSERVATION",
                )
        if isinstance(req, InspectEvidence):
            normal = data["normalized"]
            pin_refs = b.provenance[req.record_id]["raw_references"]
            require(
                normal["record_id"] == req.record_id
                and normal["payload_sha256"] == events[req.record_id]["payload_sha256"]
                and sha256(normal["payload_json"].encode()).hexdigest()
                == normal["payload_sha256"]
                and [
                    dict(
                        (k, r[k])
                        for k in ("ordinal", "raw_record_id", "payload_sha256")
                    )
                    for r in normal["raw_references"]
                ]
                == pin_refs,
                "NORMALIZED_PIN_MISMATCH",
            )
            schema.digest(normal["validation_report_sha256"])
