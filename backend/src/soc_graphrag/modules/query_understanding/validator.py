import re
from datetime import UTC, datetime
from graphlib import CycleError, TopologicalSorter
from ipaddress import ip_address
from uuid import UUID

from soc_graphrag.modules.knowledge_graph.schema_v21 import (
    RELATIONSHIP_TARGETS,
    SOURCE_TYPES,
)
from soc_graphrag.modules.query_understanding.models import (
    Capability,
    Intent,
    Interpretation,
    LiteralSubject,
    Mode,
    Objective,
    ObjectiveSubject,
    Output,
    QueryRequest,
    Reason,
    State,
)

EVENT_TYPES = {event_type: class_uid for class_uid, event_type in SOURCE_TYPES.values()}
STRICT_RULES = frozenset({"EC.03", "EC.04", "EC.05"})
RULE_SEEDS = {"EC.01": "alert", "EC.02": "dns", "EC.03-O": "ssh_login_accepted"}
ENTITY_VALUE_TYPES = {
    "Account": "USERNAME",
    "Device": "HOSTNAME",
    "IPAddress": "IP",
    "Domain": "DOMAIN",
    "URL": "URL",
}
EVENT_SELECTION_OUTPUTS = frozenset(
    {Output.EVENTS, Output.COUNT, Output.GROUPED_COUNTS, Output.EXISTS}
)
OBSERVED_VALUES = frozenset(ENTITY_VALUE_TYPES.values())
CLARIFICATIONS = {
    Reason.AMBIGUOUS_REQUEST: "Specify the events, entities or evidence you want to examine.",
    Reason.SCOPE_REQUIRED: "Specify an authorized source or verified scope for the observed value.",
    Reason.TIME_REQUIRED: "Specify the time bounds and timezone, or omit the time filter.",
    Reason.SEED_REQUIRED: "Specify a known event ID or the events to find first.",
}
_ISO_TIME = re.compile(
    r"\b\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2}(?:\.\d{1,3})?)?(?:Z|[+-]\d{2}:\d{2})\b"
)
_GRAPH_ID = re.compile(
    r"(?<![\w-])(?:[0-9a-fA-F]{64}|[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12})(?![\w-])"
)
_RELATIVE_TIME = re.compile(
    r"\b(today|yesterday|recent(?:ly)?|last\s+(?:\d+\s+)?(?:hour|day|week|month)s?|"
    r"hôm nay|hôm qua|gần đây|\d+\s+(?:phút|giờ|ngày)\s+qua)\b",
    re.IGNORECASE,
)
_QUERY_CODE = re.compile(
    r"\b(?:SELECT\b[^\n]+\bFROM\b|(?:MATCH|MERGE)\s*\(|DELETE\s+FROM\b)", re.IGNORECASE
)


class ObjectiveError(ValueError):
    def __init__(
        self,
        code: str,
        status: State = State.INVALID_OUTPUT,
        *,
        repairable: bool = True,
    ):
        super().__init__(code)
        self.code = code
        self.status = status
        self.repairable = repairable


def _contains(question: str, literal: str) -> bool:
    return (
        re.search(rf"(?<![\w@-]){re.escape(literal)}(?![\w@-])", question) is not None
    )


def _literal(subject: LiteralSubject, question: str) -> None:
    value = subject.value
    if not _contains(question, value):
        raise ObjectiveError("UNGROUNDED_LITERAL", repairable=False)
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
    objective: Objective, request: QueryRequest, specified: set[int]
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
        raise ObjectiveError("SOURCE_OUTSIDE_CONTEXT", repairable=False)
    if c.scope is not None and (
        c.scope not in ctx.allowed_scopes
        or (ctx.selected_scope is not None and c.scope != ctx.selected_scope)
        or (ctx.selected_scope is None and not _contains(request.question, c.scope))
    ):
        raise ObjectiveError("SCOPE_OUTSIDE_CONTEXT", repairable=False)
    updates = {
        "source_id": c.source_id or ctx.selected_source_id,
        "scope": c.scope or ctx.selected_scope,
    }
    if objective.expected_output is Output.ENTITIES:
        # FindEntities has no time parameter. Leave explicit bounds visible for domain rejection.
        return objective.model_copy(
            update={"constraints": c.model_copy(update=updates)}
        )
    for field in ("start_ms", "end_ms"):
        stated = getattr(c, field)
        selected = getattr(request.time, field, None)
        if selected is not None and stated not in (None, selected):
            raise ObjectiveError("TIME_OUTSIDE_REQUEST", repairable=False)
        if selected is None and stated is not None and stated not in specified:
            raise ObjectiveError(
                Reason.TIME_REQUIRED, State.NEEDS_CLARIFICATION, repairable=False
            )
        updates[field] = stated if selected is None else selected
    start, end = updates["start_ms"], updates["end_ms"]
    if start is not None and end is not None and start > end:
        raise ObjectiveError("INVALID_TIME_RANGE")
    return objective.model_copy(update={"constraints": c.model_copy(update=updates)})


def _domain(
    objective: Objective, request: QueryRequest, by_id: dict[str, Objective]
) -> None:
    c, out = objective.constraints, objective.expected_output
    if _QUERY_CODE.search(objective.goal):
        raise ObjectiveError("QUERY_CODE_IN_GOAL")
    for candidate in _GRAPH_ID.findall(objective.goal):
        if not _contains(request.question, candidate):
            raise ObjectiveError("UNGROUNDED_ID_IN_GOAL", repairable=False)
    subjects = objective.subjects
    values = {item.value_type for item in subjects if isinstance(item, LiteralSubject)}
    refs = {item.result_type for item in subjects if isinstance(item, ObjectiveSubject)}
    entity_seed = "ENTITIES" in refs or "ENTITY_ID" in values
    for ref in subjects:
        if isinstance(ref, ObjectiveSubject):
            upstream = by_id[ref.objective_id].constraints
            if (
                c.scope
                and upstream.scope
                and c.scope != upstream.scope
                or c.source_id
                and upstream.source_id
                and c.source_id != upstream.source_id
            ):
                raise ObjectiveError(
                    Reason.SCOPE_REQUIRED, State.NEEDS_CLARIFICATION, repairable=False
                )
    if c.source_event_type is not None and (
        c.source_event_type not in EVENT_TYPES
        or c.class_uid not in (None, EVENT_TYPES[c.source_event_type])
    ):
        raise ObjectiveError(
            Reason.UNSUPPORTED_DATA, State.UNSUPPORTED, repairable=False
        )
    if c.relationship_role is not None and (
        c.relationship_role not in RELATIONSHIP_TARGETS
        or (
            c.entity_type is not None
            and c.entity_type not in RELATIONSHIP_TARGETS[c.relationship_role]
        )
    ):
        raise ObjectiveError(
            Reason.UNSUPPORTED_CAPABILITY, State.UNSUPPORTED, repairable=False
        )
    if out is Output.ENTITIES:
        _entity_discovery(objective, request, values, refs)
    else:
        if values & OBSERVED_VALUES and not (c.source_id or c.scope):
            raise ObjectiveError(
                Reason.SCOPE_REQUIRED, State.NEEDS_CLARIFICATION, repairable=False
            )
        if entity_seed and out not in EVENT_SELECTION_OUTPUTS:
            raise ObjectiveError(
                Reason.UNSUPPORTED_CAPABILITY, State.UNSUPPORTED, repairable=False
            )
    if (c.group_by is not None) != (out is Output.GROUPED_COUNTS):
        raise ObjectiveError("INVALID_GROUPING")
    if c.correlation_rule in STRICT_RULES:
        raise ObjectiveError(
            Reason.BLOCKED_CORRELATION, State.UNSUPPORTED, repairable=False
        )
    if (c.correlation_rule is not None) != (out is Output.CORRELATIONS):
        raise ObjectiveError("INVALID_CORRELATION_OUTPUT")
    if out in (Output.CORRELATIONS, Output.EVIDENCE_DETAILS, Output.OBSERVATIONS) and (
        "EVENT_ID" not in values and "EVENTS" not in refs
    ):
        raise ObjectiveError(
            Reason.SEED_REQUIRED, State.NEEDS_CLARIFICATION, repairable=False
        )
    if c.correlation_rule:
        seed_type = RULE_SEEDS[c.correlation_rule]
        if (
            c.source_event_type not in (None, seed_type)
            or c.class_uid not in (None, EVENT_TYPES[seed_type])
            or any(
                by_id[item.objective_id].constraints.source_event_type
                not in (None, seed_type)
                or by_id[item.objective_id].constraints.class_uid
                not in (None, EVENT_TYPES[seed_type])
                for item in subjects
                if isinstance(item, ObjectiveSubject) and item.result_type == "EVENTS"
            )
        ):
            raise ObjectiveError("CORRELATION_SEED_TYPE_MISMATCH")
    if c.relationship_role and out in EVENT_SELECTION_OUTPUTS:
        if not entity_seed:
            raise ObjectiveError(
                Reason.SEED_REQUIRED, State.NEEDS_CLARIFICATION, repairable=False
            )
    if out in (Output.EVENTS, Output.EXISTS):
        required = Capability.EXPAND_ENTITY if entity_seed else Capability.FIND_EVENTS
    else:
        required = {
            Output.ENTITIES: Capability.FIND_ENTITIES,
            Output.COUNT: Capability.AGGREGATE,
            Output.GROUPED_COUNTS: Capability.AGGREGATE,
            Output.OBSERVATIONS: Capability.GET_EVENT,
            Output.CORRELATIONS: Capability.CORRELATE,
            Output.EVIDENCE_DETAILS: Capability.INSPECT,
        }[out]
    if required not in request.context.capabilities:
        raise ObjectiveError(
            Reason.UNSUPPORTED_CAPABILITY, State.UNSUPPORTED, repairable=False
        )
    if out in EVENT_SELECTION_OUTPUTS and (values & {"HOSTNAME", "DOMAIN", "URL"}):
        # The EventFilter contract exposes observed IP and account only.
        raise ObjectiveError(
            Reason.UNSUPPORTED_CAPABILITY, State.UNSUPPORTED, repairable=False
        )


def _entity_discovery(
    objective: Objective, request: QueryRequest, values: set[str], refs: set[str]
) -> None:
    c = objective.constraints
    # Existing FindEntities can enforce an identity scope, but has no source filter.
    # With allowed_scopes and no selected scope, execution must use one exact scoped
    # lookup per authorized token. The immutable request carries that allowlist.
    if (
        not request.context.allow_all_sources
        or any(
            value is not None
            for value in (
                c.source_id,
                c.class_uid,
                c.source_event_type,
                c.start_ms,
                c.end_ms,
                c.status_id,
                c.relationship_role,
            )
        )
        or refs
    ):
        raise ObjectiveError(
            Reason.UNSUPPORTED_CAPABILITY, State.UNSUPPORTED, repairable=False
        )
    if c.entity_type is None:
        raise ObjectiveError(
            Reason.AMBIGUOUS_REQUEST, State.NEEDS_CLARIFICATION, repairable=False
        )
    if len(objective.subjects) > 1 or values - {ENTITY_VALUE_TYPES[c.entity_type]}:
        raise ObjectiveError("ENTITY_VALUE_TYPE_MISMATCH", repairable=False)


def validate(
    draft: Interpretation, request: QueryRequest
) -> tuple[tuple[Objective, ...], tuple[str, ...]]:
    if draft.status != State.READY:
        valid = (
            CLARIFICATIONS
            if draft.status == State.NEEDS_CLARIFICATION
            else set(Reason) - CLARIFICATIONS.keys()
        )
        if draft.objectives or draft.reason not in valid:
            raise ObjectiveError("INVALID_NON_READY_RESULT")
        return (), ()
    if (
        not draft.objectives
        or draft.reason is not None
        or draft.intent == Intent.UNKNOWN
    ):
        raise ObjectiveError("INVALID_READY_RESULT")
    if draft.intent is Intent.INVESTIGATE and request.context.mode is Mode.QUERY:
        raise ObjectiveError("INTENT_MODE_MISMATCH")

    by_id = {item.objective_id: item for item in draft.objectives}
    if len(by_id) != len(draft.objectives):
        raise ObjectiveError("DUPLICATE_OBJECTIVE_ID")
    for item in draft.objectives:
        deps = set(item.depends_on)
        if item.objective_id in deps:
            raise ObjectiveError("SELF_DEPENDENCY")
        if not deps <= by_id.keys():
            raise ObjectiveError("UNKNOWN_DEPENDENCY")
        if len(deps) != len(item.depends_on):
            raise ObjectiveError("DUPLICATE_DEPENDENCY")
        for subject in item.subjects:
            if isinstance(subject, ObjectiveSubject):
                if subject.objective_id not in deps:
                    raise ObjectiveError("REFERENCE_NOT_IN_DEPENDENCIES")
                if by_id[subject.objective_id].expected_output != subject.result_type:
                    raise ObjectiveError("REFERENCE_OUTPUT_MISMATCH")
            else:
                _literal(subject, request.question)
    try:
        order = tuple(
            TopologicalSorter(
                {item.objective_id: item.depends_on for item in draft.objectives}
            ).static_order()
        )
    except CycleError:
        raise ObjectiveError("DEPENDENCY_CYCLE") from None

    specified = _request_times(request.question)
    objectives = tuple(
        _apply_context(item, request, specified) for item in draft.objectives
    )
    effective = {item.objective_id: item for item in objectives}
    for item in objectives:
        _domain(item, request, effective)
    if (
        request.time
        and (request.time.start_ms is not None or request.time.end_ms is not None)
        and all(item.expected_output is Output.ENTITIES for item in objectives)
    ):
        raise ObjectiveError(
            Reason.TIME_REQUIRED, State.NEEDS_CLARIFICATION, repairable=False
        )
    effective_times = {
        bound
        for item in objectives
        for bound in (item.constraints.start_ms, item.constraints.end_ms)
        if bound is not None
    }
    if request.time is None and (
        _RELATIVE_TIME.search(request.question) or not specified <= effective_times
    ):
        raise ObjectiveError(
            Reason.TIME_REQUIRED, State.NEEDS_CLARIFICATION, repairable=False
        )
    if (
        specified
        and request.time is None
        and any(
            item.expected_output in EVENT_SELECTION_OUTPUTS
            and any(
                isinstance(s, ObjectiveSubject) and s.result_type == "ENTITIES"
                for s in item.subjects
            )
            and not specified <= {item.constraints.start_ms, item.constraints.end_ms}
            for item in objectives
        )
    ):
        raise ObjectiveError(
            Reason.TIME_REQUIRED, State.NEEDS_CLARIFICATION, repairable=False
        )
    signatures = set()
    for item in objectives:
        signature = (
            item.expected_output,
            item.constraints.model_dump_json(),
            frozenset(item.depends_on),
            frozenset(subject.model_dump_json() for subject in item.subjects),
        )
        if signature in signatures:
            raise ObjectiveError("DUPLICATE_OBJECTIVE")
        signatures.add(signature)
    return objectives, order
