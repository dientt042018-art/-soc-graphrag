from dataclasses import replace

from soc_graphrag.modules.graph_retrieval import PlanStatus, RetrievalPlanner
from soc_graphrag.modules.graph_retrieval.models import (
    CorrelateEventParameters,
    ExecutionStatus,
    FindEventsParameters,
    RetrievalPlan,
)
from soc_graphrag.modules.graphrag.query_models import (
    Constraints,
    LiteralSubject,
    Mode,
    Objective,
    ObjectiveSubject,
    Output,
    QueryResult,
    State,
    TimeWindow,
)
from soc_graphrag.modules.graphrag.query_understanding import (
    validate_investigation_objectives,
)
from soc_graphrag.modules.graphrag.validator import ObjectiveError

from .evaluator import Inventory
from .models import Hypothesis, RetrievalStage, Task
from .playbooks import FACT_CATALOG, FACT_TASKS, Catalog, load_catalog

_EVIDENCE_FIELDS = {
    "alert": ("analytic_uid",),
    "http_request": ("response_code",),
    "user_auth": ("status_id", "record_time_ms"),
    "ssh_login_accepted": ("status_id", "record_time_ms"),
}


def build(
    query: QueryResult,
    anchor: Objective,
    subject: LiteralSubject,
    tasks: tuple[Task, ...],
    planner: RetrievalPlanner,
    *,
    include_base: bool,
) -> tuple[QueryResult | None, tuple[str, ...]]:
    current, diagnostics, _ = _build(
        query, anchor, subject, tasks, planner, include_base=include_base
    )
    return current, diagnostics


def _build(
    query: QueryResult,
    anchor: Objective,
    subject: LiteralSubject,
    tasks: tuple[Task, ...],
    planner: RetrievalPlanner,
    *,
    include_base: bool,
) -> tuple[QueryResult | None, tuple[str, ...], RetrievalPlan | None]:
    accepted_plan = None
    current = query if include_base else None
    objectives = list(query.objectives if include_base else ())
    c = anchor.constraints
    supplementary_time = None
    if not include_base:
        if (
            query.status is not State.READY
            or query.supplementary_time is not None
            or anchor not in query.objectives
        ):
            return None, ("INVALID_INVESTIGATION_ANCHOR",), None
        supplementary_time = TimeWindow(start_ms=c.start_ms, end_ms=c.end_ms)
    authority = Constraints(
        source_id=c.source_id, scope=c.scope, start_ms=c.start_ms, end_ms=c.end_ms
    )
    diagnostics = []
    for task in dict.fromkeys(tasks):
        output = Output.EVENTS
        subjects = (subject,)
        fields = authority.model_dump()
        if task == "alert_flow":
            seed = next(
                (
                    o
                    for o in objectives
                    if o.expected_output is Output.EVENTS
                    and o.constraints
                    == Constraints(**(fields | {"source_event_type": "alert"}))
                    and o.subjects == (subject,)
                    and not o.referenced_objective_ids
                ),
                None,
            )
            if seed is None:
                diagnostics.append("alert_flow:SEED_REQUIRED")
                continue
            subjects = (
                ObjectiveSubject(
                    kind="OBJECTIVE",
                    objective_id=seed.objective_id,
                ),
            )
            output = Output.CORRELATIONS
            fields["correlation_rule"] = "EC.01"
        else:
            fields["source_event_type"] = task
        constraints = Constraints(**fields)
        if any(
            o.expected_output == output
            and o.constraints == constraints
            and o.subjects == subjects
            for o in objectives
        ):
            continue
        if len(objectives) >= planner.budget.max_objectives:
            diagnostics.append(f"{task}:OBJECTIVE_BUDGET")
            continue
        used = {o.objective_id for o in objectives}
        identifier = next(
            f"pb_task_{index}"
            for index in range(1, 17)
            if f"pb_task_{index}" not in used
        )
        candidate = Objective(
            objective_id=identifier,
            subjects=subjects,
            constraints=constraints,
            expected_output=output,
        )
        try:
            validated = validate_investigation_objectives(
                query.request,
                (*objectives, candidate),
                supplementary_time=supplementary_time,
            )
        except ObjectiveError as exc:
            diagnostics.append(f"{task}:{exc.code}")
            continue
        plan = planner.plan(validated)
        if plan.status is not PlanStatus.READY:
            diagnostics.append(f"{task}:{plan.reason}")
            continue
        accepted_plan = plan.plan
        current = validated
        objectives = list(validated.objectives)
    return current, tuple(diagnostics), accepted_plan


def _trusted_stages(query, stages):
    context = query.request.context
    return tuple(
        stage
        for stage in stages
        if stage.plan is not None
        and stage.plan.context == context
        and stage.execution is not None
        and stage.execution.status
        in (ExecutionStatus.COMPLETE, ExecutionStatus.PARTIAL)
        and (
            stage.execution.environment_id,
            stage.execution.graph_target_id,
            stage.execution.mode,
        )
        == (str(context.environment_id), str(context.graph_target_id), context.mode)
    )


def _reads(stages):
    for stage in stages:
        planned = {step.step_id: step for step in stage.plan.steps}
        for result in stage.execution.steps:
            step = planned.get(result.step_id)
            if (
                step
                and result.objective_id == step.objective_id
                and result.operation == step.parameters.operation
            ):
                yield stage.number, step, result, planned


def _ec01_coverage(alert_filter, reads, inventory):
    """Only accept completed seed checks proved by a plan in the same authority envelope."""
    seed_filter = replace(alert_filter, source_event_type=None, observed_ip=None)
    checked = set()
    attempted = False
    for stage, step, result, planned in reads:
        parameters = step.parameters
        if (
            not isinstance(parameters, CorrelateEventParameters)
            or parameters.rule != "EC.01"
            or parameters.seed_filter != seed_filter
            or not step.input_bindings
        ):
            continue
        parent = planned.get(step.input_bindings[0].upstream_step_id)
        if parent is None or parent.parameters != FindEventsParameters(
            filters=alert_filter
        ):
            continue
        attempted |= bool(
            result.tool_calls
            or result.correlation_seeds
            or result.status is ExecutionStatus.PARTIAL
        )
        refs = {ref.key for ref in result.evidence if ref.kind == "correlations"}
        matches = {
            row["seed_record_id"]
            for ref, row in inventory.correlations
            if ref.stage == stage
            and ref.key in refs
            and row.get("rule") == "EC.01"
            and row.get("outcome") == "IDENTIFIER_MATCH_MS"
            and row.get("physical_edge") is False
        }
        checked.update(
            seed.record_id
            for seed in result.correlation_seeds
            if seed.rule == "EC.01"
            and seed.complete
            and seed.record_id in inventory.checked_alerts
            and (
                seed.status == "UNMATCHED"
                or seed.status == "MATCHED"
                and seed.record_id in matches
            )
        )
    return checked, attempted


def _missing_fields(task, props):
    fields = _EVIDENCE_FIELDS.get(task, ())
    if task == "http_request" and props.get("response_code") == 404:
        fields += (
            "request_path",
            "record_time_ms",
            "src_ip",
            "host_scope",
            "source_id",
        )
    return any(props.get(field) is None for field in fields)


def _anchor_basis(query, anchor, stages):
    """An Objective ID is local to its plan; verify its step before using the refs."""
    basis = set()
    for stage in stages:
        if stage.number != 1:
            continue
        expected = RetrievalPlanner(stage.plan.budget).plan(query).plan
        if expected is None:
            continue
        step = next(
            (s for s in expected.steps if s.objective_id == anchor.objective_id), None
        )
        if step is None or step not in stage.plan.steps:
            continue
        basis.update(
            (stage.number, ref.kind, ref.key)
            for result in stage.execution.objectives
            # Gồm cả truy vấn khảo sát, vì giả thuyết được đề xuất từ chúng.
            if result.objective_id
            in stage.investigation_objectives(anchor.objective_id)
            and any(
                s.step_id == result.step_id and s.objective_id == result.objective_id
                for s in stage.plan.steps
            )
            and result.status in (ExecutionStatus.COMPLETE, ExecutionStatus.PARTIAL)
            for ref in result.evidence
            if ref.key in getattr(stage.execution.evidence_set, ref.kind)
        )
    return basis


def plan_supplementary(
    query: QueryResult,
    anchor: Objective,
    subject: LiteralSubject,
    hypotheses: tuple[Hypothesis, ...],
    stages: tuple[RetrievalStage, ...],
    planner: RetrievalPlanner,
    *,
    catalog: Catalog | None = None,
) -> tuple[QueryResult | None, tuple[str, ...]]:
    """Plan unresolved Fact evidence only; the caller supplies the remaining budget."""
    if (
        query.mode is not Mode.INVESTIGATION
        or query.request.context.mode is not Mode.INVESTIGATION
    ):
        return None, ("INVESTIGATION_MODE_REQUIRED",)
    if (
        query.status is not State.READY
        or anchor not in query.objectives
        or anchor.subjects != (subject,)
        or subject.value_type not in ("IP", "USERNAME")
    ):
        return None, ("INVALID_INVESTIGATION_ANCHOR",)

    eligible = _trusted_stages(query, stages)
    basis = (
        _anchor_basis(query, anchor, eligible)
        if any(h.basis_evidence for h in hypotheses)
        else set()
    )
    required: dict[Task, None] = {}
    diagnostics = []
    for hypothesis in hypotheses:
        if hypothesis.anchor_objective_id != anchor.objective_id:
            diagnostics.append("HYPOTHESIS_ANCHOR_MISMATCH")
            continue
        if any(
            subject.value_type not in FACT_CATALOG[fact.predicate][1]
            for fact in hypothesis.facts
        ):
            diagnostics.append("HYPOTHESIS_SUBJECT_MISMATCH")
            continue
        if any(
            (ref.stage, ref.kind, ref.key) not in basis
            for ref in hypothesis.basis_evidence
        ):
            diagnostics.append("HYPOTHESIS_BASIS_OUTSIDE_ANCHOR")
            continue
        for fact in hypothesis.facts:
            required.update(dict.fromkeys(FACT_TASKS[fact.predicate]))
    if not required:
        return None, tuple(dict.fromkeys(diagnostics))

    inventory = Inventory(eligible, subject, anchor)
    reads = tuple(_reads(eligible))
    tasks: list[Task] = []
    alert_filter = None
    complete_alerts = ()
    needed_seeds = 1
    for task in required:
        if task == "alert_flow":
            continue
        candidate, notes, candidate_plan = _build(
            query, anchor, subject, (task,), planner, include_base=False
        )
        if candidate is None or candidate_plan is None:
            diagnostics.extend(notes)
            continue
        wanted = candidate_plan.steps[0].parameters
        previous = tuple(
            result
            for _, step, result, _ in reads
            if step.parameters == wanted and step.output is Output.EVENTS
        )
        complete = tuple(
            result for result in previous if result.status is ExecutionStatus.COMPLETE
        )
        if task == "alert":
            alert_filter = wanted.filters
            complete_alerts = complete
        if complete:
            if task != "alert" or "alert_flow" not in required:
                keys = {
                    ref.key
                    for result in complete
                    for ref in result.evidence
                    if ref.kind == "events"
                }
                if keys - inventory.events.keys():
                    diagnostics.append(f"{task}:EVIDENCE_REFERENCE_UNAVAILABLE")
                if any(
                    _missing_fields(task, inventory.events[key].props)
                    for key in keys & inventory.events.keys()
                ):
                    diagnostics.append(f"{task}:EVIDENCE_FIELDS_MISSING")
            continue
        if any(
            result.tool_calls or result.status is ExecutionStatus.PARTIAL
            for result in previous
        ):
            diagnostics.append(f"{task}:RETRIEVAL_INCOMPLETE")
        else:
            tasks.append(task)

    if "alert_flow" in required:
        if complete_alerts:
            ids = {
                ref.key
                for result in complete_alerts
                for ref in result.evidence
                if ref.kind == "events"
            }
            if ids - inventory.events.keys():
                diagnostics.append("alert_flow:SEED_EVIDENCE_UNAVAILABLE")
            else:
                policy = catalog if catalog is not None else load_catalog()
                signatures = {
                    signature
                    for template in policy.hypotheses
                    if any(
                        fact.predicate == "APPROVED_ALERT_SIGNATURE"
                        for fact in template.facts
                    )
                    for signature in template.signature_ids
                }
                seeds = {
                    key
                    for key in ids
                    if inventory.events[key].props.get("analytic_uid") in signatures
                }
                if any(
                    not inventory.events[key].props.get("analytic_uid") for key in ids
                ):
                    diagnostics.append("alert_flow:SEED_SIGNATURE_UNAVAILABLE")
                checked, attempted = _ec01_coverage(alert_filter, reads, inventory)
                if not seeds:
                    diagnostics.append("alert_flow:SEED_REQUIRED")
                elif seeds - checked:
                    if attempted:
                        diagnostics.append("alert_flow:RETRIEVAL_INCOMPLETE")
                    else:
                        needed_seeds = len(seeds - checked)
                        tasks.extend(("alert", "alert_flow"))
        elif "alert" in tasks:
            tasks.append("alert_flow")
        else:
            diagnostics.append("alert_flow:SEED_REQUIRED")

    planned, notes = build(
        query, anchor, subject, tuple(tasks), planner, include_base=False
    )
    if "alert_flow" in tasks:
        has_flow = planned and any(
            o.constraints.correlation_rule == "EC.01" for o in planned.objectives
        )
        # INT.10B charges no minimum tool call for a bound step. Reserve one here
        # when the outstanding work includes at least one actual correlation.
        too_few_calls = (
            has_flow and len(planned.objectives) > planner.budget.max_tool_calls
        )
        if has_flow and not too_few_calls:
            if (
                len(planned.objectives) - 1 + needed_seeds
                > planner.budget.max_tool_calls
            ):
                diagnostics.append("alert_flow:RETRIEVAL_CALL_BUDGET_EXCEEDED")
            if needed_seeds > planner.budget.max_seed_ids:
                diagnostics.append("alert_flow:SEED_BUDGET")
        if too_few_calls or (not has_flow and complete_alerts):
            flow_notes = (
                ("alert_flow:RETRIEVAL_CALL_BUDGET_EXCEEDED",)
                if too_few_calls
                else tuple(note for note in notes if note.startswith("alert_flow:"))
            )
            useful = tuple(
                task
                for task in tasks
                if task != "alert_flow" and not (task == "alert" and complete_alerts)
            )
            planned, notes = build(
                query, anchor, subject, useful, planner, include_base=False
            )
            notes += flow_notes
    return planned, tuple(dict.fromkeys((*diagnostics, *notes)))
