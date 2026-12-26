import re
from datetime import UTC, datetime
from graphlib import CycleError, TopologicalSorter
from ipaddress import ip_address
from uuid import UUID

from soc_graphrag.modules.graphrag.query_models import (
    MAX_OBJECTIVES,
    SUBJECT_ENTITY_TYPES,
    Interpretation,
    LiteralSubject,
    Mode,
    Objective,
    ObjectiveSubject,
    Output,
    QueryRequest,
    Reason,
    State,
    TimeWindow,
)
from soc_graphrag.modules.knowledge_graph.schema_v21 import (
    RELATIONSHIP_TARGETS,
    SOURCE_TYPES,
)

EVENT_TYPES = {event_type: class_uid for class_uid, event_type in SOURCE_TYPES.values()}
RULE_SEEDS = {"EC.01": "alert", "EC.02": "dns", "EC.03-O": "ssh_login_accepted"}
ENTITY_VALUE_TYPES = {entity: value for value, entity in SUBJECT_ENTITY_TYPES.items()}
EVENT_SELECTION_OUTPUTS = frozenset(
    {Output.EVENTS, Output.AGGREGATION, Output.EXISTS}
)
CLARIFICATIONS = {
    Reason.AMBIGUOUS_REQUEST: "Specify the events, entities or evidence you want to examine.",
    Reason.SCOPE_REQUIRED: "Specify the authorized source or verified scope required by this operation.",
    Reason.TIME_REQUIRED: "Specify the time bounds and timezone, or omit the time filter.",
    Reason.SEED_REQUIRED: "Specify a known event ID or the events to find first.",
    Reason.INVESTIGATION_MODE_REQUIRED: (
        "Chọn chế độ Investigation để chạy Playbook, hoặc nêu bằng chứng cụ thể cần truy xuất trong Query."
    ),
}


def clarification_for(reason: str | None, mode: Mode) -> str | None:
    if reason == Reason.AMBIGUOUS_REQUEST and mode is Mode.INVESTIGATION:
        return "Specify the subject or the investigative goal that is unclear."
    return CLARIFICATIONS.get(reason)


_ISO_TIME = re.compile(
    r"\b\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2}(?:\.\d{1,3})?)?(?:Z|[+-]\d{2}:\d{2})\b"
)
_GRAPH_ID = re.compile(
    r"(?<![\w-])(?:[0-9a-fA-F]{64}|[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12})(?![\w-])"
)
_RELATIVE_TIME = re.compile(
    r"\b(today|yesterday|recent(?:ly)?|last\s+(?:\d+\s+)?(?:hour|day|week|month)s?|"
    r"hôm nay|hôm qua|tối qua|gần đây|đầu\s+ca\s+trực|\d+\s+(?:phút|giờ|ngày)\s+qua)\b",
    re.IGNORECASE,
)


class ObjectiveError(ValueError):
    def __init__(
        self,
        code: str,
        status: State = State.INVALID_OUTPUT,
    ):
        super().__init__(code)
        self.code = code
        self.status = status


def _contains(question: str, literal: str) -> bool:
    return (
        re.search(rf"(?<![\w@-]){re.escape(literal)}(?![\w@-])", question) is not None
    )


def _literal(subject: LiteralSubject, question: str) -> None:
    value = subject.value
    if not _contains(question, value):
        raise ObjectiveError("UNGROUNDED_LITERAL")
    if subject.value_type == "EVENT_ID":
        try:
            if UUID(value).version != 5 or str(UUID(value)) != value:
                raise ValueError
        except ValueError:
            raise ObjectiveError("INVALID_EVENT_ID") from None
    elif subject.value_type == "ENTITY_ID" and not re.fullmatch(r"[0-9a-f]{64}", value):
        raise ObjectiveError("INVALID_ENTITY_ID")
    elif subject.value_type == "IP":
        try:
            ip_address(value)
        except ValueError:
            raise ObjectiveError("INVALID_IP") from None
    elif subject.value_type in {"USERNAME", "HOSTNAME", "DOMAIN"} and any(
        ch.isspace() for ch in value
    ):
        raise ObjectiveError("INVALID_LITERAL")
    elif _GRAPH_ID.fullmatch(value) and subject.value_type not in {
        "EVENT_ID",
        "ENTITY_ID",
    }:
        raise ObjectiveError("GRAPH_ID_WRONG_TYPE")


def _request_times(question: str) -> set[int]:
    timestamps = set()
    for value in _ISO_TIME.findall(question):
        try:
            elapsed = datetime.fromisoformat(value) - datetime(1970, 1, 1, tzinfo=UTC)
            timestamps.add(
                elapsed.days * 86_400_000
                + elapsed.seconds * 1000
                + elapsed.microseconds // 1000
            )
        except ValueError:
            continue
    return timestamps


def _apply_context(
    objective: Objective,
    request: QueryRequest,
    specified: set[int],
    supplementary_time: TimeWindow | None,
) -> Objective:
    c, ctx = objective.constraints, request.context
    if c.source_id is not None and (
        c.source_id.version != 4
        or not ctx.permits_source(c.source_id)
        or (
            ctx.selected_source_id is not None and c.source_id != ctx.selected_source_id
        )
        or (
            ctx.selected_source_id is None
            and not _contains(request.question, str(c.source_id))
        )
    ):
        raise ObjectiveError("SOURCE_OUTSIDE_CONTEXT")
    if c.scope is not None and (
        c.scope not in ctx.allowed_scopes
        or (ctx.selected_scope is not None and c.scope != ctx.selected_scope)
        or (ctx.selected_scope is None and not _contains(request.question, c.scope))
    ):
        raise ObjectiveError("SCOPE_OUTSIDE_CONTEXT")
    updates = {
        "source_id": c.source_id or ctx.selected_source_id,
        "scope": c.scope or ctx.selected_scope,
    }
    if supplementary_time is not None and (c.start_ms, c.end_ms) != (
        supplementary_time.start_ms,
        supplementary_time.end_ms,
    ):
        raise ObjectiveError("TIME_OUTSIDE_REQUEST")
    if objective.expected_output is Output.ENTITIES:
        # FindEntities has no time parameter. Leave explicit bounds visible for domain rejection.
        return objective.model_copy(
            update={"constraints": c.model_copy(update=updates)}
        )
    for field in ("start_ms", "end_ms"):
        stated = getattr(c, field)
        selected = getattr(request.time, field, None)
        if (
            selected is not None
            and stated != selected
            and (stated is not None or supplementary_time is not None)
        ):
            raise ObjectiveError("TIME_OUTSIDE_REQUEST")
        if selected is None and stated is not None and stated not in specified:
            raise ObjectiveError(Reason.TIME_REQUIRED, State.NEEDS_CLARIFICATION)
        updates[field] = stated if selected is None else selected
    start, end = updates["start_ms"], updates["end_ms"]
    if start is not None and end is not None and start > end:
        raise ObjectiveError("INVALID_TIME_RANGE")
    return objective.model_copy(update={"constraints": c.model_copy(update=updates)})


def _domain(
    objective: Objective, request: QueryRequest, by_id: dict[str, Objective]
) -> None:
    c, out = objective.constraints, objective.expected_output
    subjects = objective.subjects
    references = tuple(s for s in subjects if isinstance(s, ObjectiveSubject))
    if len(references) > 1:
        raise ObjectiveError("DEPENDENCY_REQUIRES_SINGLE_TYPED_REFERENCE")
    values = {item.value_type for item in subjects if isinstance(item, LiteralSubject)}
    refs = {
        by_id[item.objective_id].expected_output.value
        for item in subjects
        if isinstance(item, ObjectiveSubject)
    }
    entity_seed = bool(refs & {"ENTITIES", "OBSERVATIONS", "AGGREGATION"}) or "ENTITY_ID" in values
    for ref in subjects:
        if isinstance(ref, ObjectiveSubject):
            parent = by_id[ref.objective_id]
            upstream = parent.constraints
            if parent.expected_output is Output.AGGREGATION:
                group = parent.aggregation.group_by if parent.aggregation else None
                if group is None or group.target not in {"ENTITY_ID", "ENTITY_VALUE"} or out not in {Output.EVENTS, Output.EXISTS}:
                    raise ObjectiveError(Reason.UNSUPPORTED_CAPABILITY, State.UNSUPPORTED)
                if ref.source_role is not None:
                    raise ObjectiveError("UNSUPPORTED_REFERENCE_SOURCE_ROLE")
                role = ref.relationship_role or c.relationship_role
                if (c.entity_type is not None and c.entity_type != group.entity_type) or (
                    role is not None and group.entity_type not in RELATIONSHIP_TARGETS.get(role, ())
                ):
                    raise ObjectiveError("RELATIONSHIP_ENTITY_TYPE_MISMATCH")
            elif parent.expected_output is Output.OBSERVATIONS:
                if ref.source_role is None:
                    raise ObjectiveError("OBSERVATION_SOURCE_ROLE_REQUIRED")
                targets = RELATIONSHIP_TARGETS[ref.source_role]
                if c.entity_type is not None and c.entity_type not in targets:
                    raise ObjectiveError("RELATIONSHIP_ENTITY_TYPE_MISMATCH")
                role = ref.relationship_role or c.relationship_role
                if role is not None and not set(targets).intersection(RELATIONSHIP_TARGETS.get(role, ())):
                    raise ObjectiveError("RELATIONSHIP_ENTITY_TYPE_MISMATCH")
            elif ref.source_role is not None:
                raise ObjectiveError("UNSUPPORTED_REFERENCE_SOURCE_ROLE")
            if ref.relationship_role is not None and parent.expected_output not in {Output.OBSERVATIONS, Output.AGGREGATION} and (
                parent.expected_output is not Output.ENTITIES
                or upstream.entity_type not in RELATIONSHIP_TARGETS[ref.relationship_role]
            ):
                raise ObjectiveError("RELATIONSHIP_ENTITY_TYPE_MISMATCH")
            if (
                c.scope
                and upstream.scope
                and c.scope != upstream.scope
                or c.source_id
                and upstream.source_id
                and c.source_id != upstream.source_id
            ):
                raise ObjectiveError("DEPENDENCY_CONTEXT_MISMATCH")
    if c.source_event_type is not None:
        class_uid = EVENT_TYPES.get(c.source_event_type)
        if class_uid is None:
            raise ObjectiveError(Reason.UNSUPPORTED_DATA, State.UNSUPPORTED)
        if c.class_uid not in (None, class_uid):
            raise ObjectiveError("EVENT_SELECTOR_MISMATCH")
    if c.relationship_role is not None:
        targets = RELATIONSHIP_TARGETS.get(c.relationship_role)
        if targets is None:
            raise ObjectiveError(Reason.UNSUPPORTED_CAPABILITY, State.UNSUPPORTED)
        if c.entity_type is not None and c.entity_type not in targets:
            raise ObjectiveError("RELATIONSHIP_ENTITY_TYPE_MISMATCH")
    if c.entity_type is not None and any(
        isinstance(s, LiteralSubject)
        and s.value_type == "ENTITY_ID"
        and s.relationship_role is not None
        and c.entity_type not in RELATIONSHIP_TARGETS[s.relationship_role]
        for s in subjects
    ):
        raise ObjectiveError("RELATIONSHIP_ENTITY_TYPE_MISMATCH")
    if out is Output.ENTITIES:
        _entity_discovery(objective, values, refs)
    else:
        if entity_seed and out not in EVENT_SELECTION_OUTPUTS:
            raise ObjectiveError(Reason.UNSUPPORTED_CAPABILITY, State.UNSUPPORTED)
    if (c.property_filters or any(s.relationship_role for s in subjects)) and out not in EVENT_SELECTION_OUTPUTS:
        raise ObjectiveError(Reason.UNSUPPORTED_CAPABILITY, State.UNSUPPORTED)
    if c.relationship_role and any(
        s.relationship_role not in (None, c.relationship_role) for s in subjects
    ):
        raise ObjectiveError("RELATIONSHIP_ROLE_MISMATCH")
    if (c.correlation_rule is not None) != (out is Output.CORRELATIONS):
        raise ObjectiveError("INVALID_CORRELATION_OUTPUT")
    if c.relationship_role and out in EVENT_SELECTION_OUTPUTS and not entity_seed:
        raise ObjectiveError(Reason.SEED_REQUIRED, State.NEEDS_CLARIFICATION)
    if out is Output.CORRELATIONS and refs != {"EVENTS"}:
        raise ObjectiveError("CORRELATION_REQUIRES_TYPED_EVENT_SEEDS")
    if out in (Output.EVIDENCE_DETAILS, Output.OBSERVATIONS) and (
        "EVENT_ID" not in values and not refs.intersection({"EVENTS", "CORRELATIONS"})
    ):
        raise ObjectiveError(Reason.SEED_REQUIRED, State.NEEDS_CLARIFICATION)
    if "CORRELATIONS" in refs and out not in {Output.EVENTS, Output.OBSERVATIONS, Output.EVIDENCE_DETAILS}:
        raise ObjectiveError(Reason.UNSUPPORTED_CAPABILITY, State.UNSUPPORTED)
    if any(
        (
            by_id[subject.objective_id].expected_output in {Output.EVENTS, Output.CORRELATIONS}
            and out
            not in {
                Output.EVENTS,
                Output.OBSERVATIONS,
                Output.EVIDENCE_DETAILS,
                Output.CORRELATIONS,
            }
        )
        or (
            by_id[subject.objective_id].expected_output in {Output.ENTITIES, Output.OBSERVATIONS, Output.AGGREGATION}
            and out not in {Output.EVENTS, Output.EXISTS}
        )
        for subject in references
    ):
        raise ObjectiveError(Reason.UNSUPPORTED_CAPABILITY, State.UNSUPPORTED)


def _entity_discovery(objective: Objective, values: set[str], refs: set[str]) -> None:
    c = objective.constraints
    if refs or any(
        value is not None
        for value in (
            c.class_uid,
            c.source_event_type,
            c.start_ms,
            c.end_ms,
            c.status_id,
            c.relationship_role,
        )
    ):
        raise ObjectiveError(Reason.UNSUPPORTED_CAPABILITY, State.UNSUPPORTED)
    if c.entity_type is None:
        raise ObjectiveError(Reason.AMBIGUOUS_REQUEST, State.NEEDS_CLARIFICATION)
    if len(objective.subjects) > 1 or values - {ENTITY_VALUE_TYPES[c.entity_type]}:
        raise ObjectiveError("ENTITY_VALUE_TYPE_MISMATCH")


def validate(
    draft: Interpretation | tuple[Objective, ...],
    request: QueryRequest,
    *,
    supplementary_time: TimeWindow | None = None,
) -> tuple[tuple[Objective, ...], tuple[str, ...]]:
    if (
        supplementary_time is not None
        and request.context.mode is not Mode.INVESTIGATION
    ):
        raise ObjectiveError("INVESTIGATION_MODE_REQUIRED")
    if isinstance(draft, Interpretation) and draft.status != State.READY:
        valid = (
            CLARIFICATIONS
            if draft.status == State.NEEDS_CLARIFICATION
            else set(Reason) - CLARIFICATIONS.keys()
        )
        if (
            draft.objectives
            or draft.reason not in valid
            or (
                draft.reason == Reason.INVESTIGATION_MODE_REQUIRED
                and request.context.mode is not Mode.QUERY
            )
        ):
            raise ObjectiveError("INVALID_NON_READY_RESULT")
        return (), ()
    objectives = draft.objectives if isinstance(draft, Interpretation) else draft
    if not objectives or (isinstance(draft, Interpretation) and draft.reason is not None):
        raise ObjectiveError("INVALID_READY_RESULT")
    if len(objectives) > MAX_OBJECTIVES:
        raise ObjectiveError("OBJECTIVE_LIMIT_EXCEEDED")
    return _validate_objectives(
        objectives, request, supplementary_time=supplementary_time
    )


def _validate_objectives(
    normalized: tuple[Objective, ...],
    request: QueryRequest,
    *,
    supplementary_time: TimeWindow | None = None,
) -> tuple[tuple[Objective, ...], tuple[str, ...]]:
    by_id = {item.objective_id: item for item in normalized}
    if len(by_id) != len(normalized):
        raise ObjectiveError("DUPLICATE_OBJECTIVE_ID")
    checked = []
    for item in normalized:
        refs = item.referenced_objective_ids
        deps = set(refs)
        if item.objective_id in deps:
            raise ObjectiveError("SELF_DEPENDENCY")
        if not deps <= by_id.keys():
            raise ObjectiveError("UNKNOWN_DEPENDENCY")
        if any(
            by_id[reference].expected_output not in {Output.EVENTS, Output.ENTITIES, Output.OBSERVATIONS, Output.CORRELATIONS, Output.AGGREGATION}
            for reference in refs
        ):
            raise ObjectiveError("REFERENCE_OUTPUT_MISMATCH")
        for subject in item.subjects:
            if isinstance(subject, LiteralSubject):
                _literal(subject, request.question)
        checked.append(
            item.model_copy(
                update={
                    "subjects": tuple(dict.fromkeys(item.subjects)),
                }
            )
        )
    try:
        order = tuple(
            TopologicalSorter(
                {item.objective_id: item.referenced_objective_ids for item in checked}
            ).static_order()
        )
    except CycleError:
        raise ObjectiveError("DEPENDENCY_CYCLE") from None

    specified = _request_times(request.question)
    objectives = tuple(
        _apply_context(item, request, specified, supplementary_time) for item in checked
    )
    effective = {item.objective_id: item for item in objectives}
    for item in objectives:
        _domain(item, request, effective)
    if (
        request.time
        and (request.time.start_ms is not None or request.time.end_ms is not None)
        and all(item.expected_output is Output.ENTITIES for item in objectives)
    ):
        raise ObjectiveError(Reason.TIME_REQUIRED, State.NEEDS_CLARIFICATION)
    effective_times = {
        bound
        for item in objectives
        for bound in (item.constraints.start_ms, item.constraints.end_ms)
        if bound is not None
    }
    if supplementary_time is None and (
        not specified <= effective_times
        or (
            _RELATIVE_TIME.search(request.question)
            and (
                request.time is None
                or (request.time.start_ms is None and request.time.end_ms is None)
            )
        )
    ):
        raise ObjectiveError(Reason.TIME_REQUIRED, State.NEEDS_CLARIFICATION)
    signatures = set()
    for item in objectives:
        signature = (
            item.expected_output,
            item.constraints.model_dump_json(),
            frozenset(item.referenced_objective_ids),
            frozenset(subject.model_dump_json() for subject in item.subjects),
        )
        if signature in signatures:
            raise ObjectiveError("DUPLICATE_OBJECTIVE")
        signatures.add(signature)
    return objectives, order
