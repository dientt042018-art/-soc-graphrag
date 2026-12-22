import re
from collections import Counter
from collections.abc import Callable

from soc_graphrag.modules.evidence_reasoning.models import (
    ReasoningResult,
    StageEvidenceRef,
)
from soc_graphrag.modules.knowledge_graph.schema_v21 import (
    RELATIONSHIP_TARGETS,
    SOURCE_TYPES,
)
from soc_graphrag.modules.query_understanding.models import Mode
from soc_graphrag.modules.retrieval_execution.models import ExecutionStatus, Existence

from .models import Citation, ObjectiveCoverage, ResponseContext
from .prompts import request_bytes

_EVENT_TYPES = frozenset(value[1] for value in SOURCE_TYPES.values())
_ENTITY_PREFIX = {
    "IPAddress": "IP",
    "Account": "ACCOUNT",
    "Device": "DEVICE",
    "Domain": "DOMAIN",
    "URL": "URL",
}
_NETWORK_FIELDS = ("protocol_num", "src_port", "dst_port", "direction_id")
# Controlled labels from the Suricata mappings and the verified Development signatures.
_PROTOCOL_NAMES = {1: "ICMP", 6: "TCP", 17: "UDP", 58: "ICMPv6", 132: "SCTP"}
_CLOUD_ALERT_TITLES = frozenset(
    {
        "ET POLICY GNU/Linux APT User-Agent Outbound likely related to package management",
        "ET SCAN Possible Nmap User-Agent Observed",
    }
)
_EVENT_INTEGERS = {
    "alert": ("severity_id", "analytic_type_id", *_NETWORK_FIELDS),
    "flow": (*_NETWORK_FIELDS, "start_time_ms", "end_time_ms"),
    "dns": ("rcode_id",),
    "http_request": ("response_code",),
    "ssh_login_accepted": ("status_id", "src_port"),
    "user_auth": ("status_id",),
    "user_acct": ("status_id",),
    "user_start": ("status_id",),
}
_DNS_TYPES = frozenset(
    "A AAAA CAA CNAME DNSKEY DS HTTPS MX NAPTR NS PTR RRSIG SOA SRV SVCB TXT ANY".split()
)
_RCODES = frozenset(
    "NOERROR FORMERR SERVFAIL NXDOMAIN NOTIMP REFUSED YXDOMAIN YXRRSET NXRRSET NOTAUTH NOTZONE".split()
)
_EVENT_ENUMS = {
    "dns": {"dns_query_type": _DNS_TYPES, "rcode": _RCODES},
    "http_request": {
        "http_method": frozenset(
            "GET HEAD POST PUT PATCH DELETE OPTIONS CONNECT TRACE".split()
        )
    },
    "ssh_login_accepted": {
        "auth_method": frozenset(
            {
                "publickey",
                "password",
                "keyboard-interactive",
                "hostbased",
                "gssapi-with-mic",
            }
        )
    },
}
_CORRELATION_BASIS = {
    "same replay sensor, exact flow ID, protocol, bidirectional tuple and interval": (
        "EC.01",
        "EC.02",
        "REPLAY_SENSOR_FLOW_ID_PROTOCOL_ENDPOINT_TUPLE_INTERVAL",
    ),
    "same replay host/account-label scope, positive PID, username, IP and <=2000ms": (
        "EC.03-O",
        None,
        "REPLAY_HOST_ACCOUNT_LABEL_PID_IP_WITHIN_2_SECONDS",
    ),
}
_GROUP_FIELDS = {
    "class_uid",
    "source_event_type",
    "source_id",
    "status_id",
    "scope_status",
}
_PUBLIC_KINDS = {
    "events",
    "entities",
    "relationships",
    "observations",
    "correlations",
    "aggregations",
}
_GRAPH_ID = re.compile(
    r"(?i)\b(?:[0-9a-f]{64}|[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})\b"
)
_SECRET = re.compile(
    r"(?i)https?://|www\.|[\r\n\x00-\x1f]|-----BEGIN|\b(?:bearer|basic)\s+[\w+/.-]{8,}"
    r"|\b(?:api[ _-]?key|passw(?:or)?d|password|secret|credential|authorization|cookie|token)"
    r"\s*(?:[:=]|\bis\b)\s*\S+|\b(?:AIza|ghp_|github_pat_|sk-|xox[baprs]-)[A-Za-z0-9_-]{8,}"
    r"|\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+|[\w+/=]{40,}"
)


class ContextError(ValueError):
    pass


def coverage_of(reasoning: ReasoningResult) -> tuple[ObjectiveCoverage, ...]:
    rows = []
    for stage in reasoning.stages:
        if stage.execution is None:
            continue
        by_step = {step.step_id: step for step in stage.execution.steps}
        for row in stage.execution.objectives:
            step = by_step.get(row.step_id)
            aggregate = stage.execution.evidence_set.aggregations.get(row.step_id, {})
            rows.append(
                ObjectiveCoverage(
                    stage=stage.number,
                    objective_id=row.objective_id,
                    output=row.output,
                    status=row.status,
                    exact_count=row.exact_count
                    if row.status is ExecutionStatus.COMPLETE
                    else None,
                    exists=row.exists
                    if row.status is ExecutionStatus.COMPLETE
                    or row.exists is Existence.TRUE
                    else Existence.UNKNOWN
                    if row.exists is not None
                    else None,
                    uncovered_seeds=step.uncovered_seeds if step else 0,
                    groups=tuple(aggregate.get("groups", ()))
                    if row.status is ExecutionStatus.COMPLETE
                    and aggregate.get("complete") is True
                    else (),
                )
            )
    return tuple(rows)


def _safe_row(kind: str, row: dict, *, for_response: bool = False) -> dict:
    props = row.get("props", {})
    if kind == "events":
        event_type = props.get("source_event_type")
        if not isinstance(event_type, str) or event_type not in _EVENT_TYPES:
            return {}
        result = {
            k: props[k]
            for k in (
                "class_uid",
                "activity_id",
                "record_time_ms",
                *_EVENT_INTEGERS[event_type],
            )
            if type(props.get(k)) is int
        }
        result["event_type"] = event_type
        for field, allowed in _EVENT_ENUMS.get(event_type, {}).items():
            if isinstance(value := props.get(field), str) and value in allowed:
                result[field] = value
        if (
            event_type == "alert"
            and isinstance(uid := props.get("analytic_uid"), str)
            and re.fullmatch(r"[0-9]{1,12}", uid)
        ):
            result["analytic_uid"] = uid
        if for_response:
            title = props.get("finding_title")
            if (
                event_type == "alert"
                and isinstance(title, str)
                and title in _CLOUD_ALERT_TITLES
            ):
                result["finding_title"] = title
            if protocol := _PROTOCOL_NAMES.get(result.get("protocol_num")):
                result["protocol_name"] = protocol
        return result
    if kind == "entities":
        value = props.get("entity_type")
        return (
            {"entity_type": value}
            if isinstance(value, str) and value in _ENTITY_PREFIX
            else {}
        )
    if kind == "correlations":
        rule, outcome = row.get("rule"), row.get("outcome")
        if (rule, outcome) not in (
            ("EC.01", "IDENTIFIER_MATCH_MS"),
            ("EC.02", "IDENTIFIER_MATCH_MS"),
            ("EC.03-O", "OBSERVATION_CANDIDATE"),
        ):
            return {}
        result = {"rule": rule, "outcome": outcome}
        if isinstance(reason := row.get("reason"), str):
            first, second, basis = _CORRELATION_BASIS.get(reason, (None, None, None))
            if rule in (first, second):
                result["basis"] = basis
        return result
    if kind == "aggregations":
        return (
            {"exact_count": row["count"]}
            if row.get("complete") is True and type(row.get("count")) is int
            else {}
        )
    observation = row.get("observation", {}) if kind == "observations" else {}
    role = observation.get("role") if kind == "observations" else row.get("type")
    if not isinstance(role, str) or role not in (
        RELATIONSHIP_TARGETS.keys() | {"DNS_ANSWER_OCCURRENCE", "EVIDENCE_OCCURRENCE"}
        if kind == "observations"
        else RELATIONSHIP_TARGETS
    ):
        return {}
    safe = {"role": role}
    if observation.get("identity_status") in (
        "CONTEXT_ONLY",
        "FALLBACK_ONLY",
        "RESOLVED_OBSERVED_LABEL",
    ):
        safe["identity_status"] = observation["identity_status"]
    qualifiers = observation.get("qualifiers", {})
    if (
        isinstance(rrtype := qualifiers.get("record_type"), str)
        and rrtype in _DNS_TYPES
    ):
        safe["record_type"] = rrtype
    return safe


def _identity(ref: StageEvidenceRef) -> tuple:
    return ref.stage, ref.kind, ref.key


def build_context(
    reasoning: ReasoningResult,
    *,
    max_input_bytes: int = 24_000,
    max_evidence: int = 48,
    measure_request: Callable[[Mode, dict], int] | None = None,
) -> ResponseContext:
    # INT.10D supplies its own measurement/projection contract. Keep it intact.
    for_response = measure_request is None
    measure = measure_request or request_bytes
    mode = reasoning.query.mode
    trust = reasoning.query.request.context
    if mode != trust.mode or (
        mode == "QUERY" and (reasoning.assessments or reasoning.hypotheses)
    ):
        raise ContextError("UNTRUSTED_RETRIEVAL")
    by_stage = {}
    objective_refs = {}
    group_fields = {}
    criteria = {}
    refs = {}
    coverage = coverage_of(reasoning)
    for stage in reasoning.stages:
        e = stage.execution
        if stage.number in by_stage or (
            e
            and (
                (e.environment_id, e.graph_target_id, e.mode)
                != (str(trust.environment_id), str(trust.graph_target_id), mode)
                or e.status is ExecutionStatus.FAILED
            )
        ):
            raise ContextError("UNTRUSTED_RETRIEVAL")
        by_stage[stage.number] = e
        if e:
            for o in e.objectives:
                key = (stage.number, o.objective_id)
                if key in objective_refs:
                    raise ContextError("DUPLICATE_OBJECTIVE")
                objective_refs[key] = tuple(
                    StageEvidenceRef(stage=stage.number, kind=r.kind, key=r.key)
                    for r in o.evidence
                )
                group_fields[key] = e.evidence_set.aggregations.get(o.step_id, {}).get(
                    "group_by"
                )
    for objective in reasoning.query.objectives:
        constraints = objective.constraints
        criteria[1, objective.objective_id] = {
            field: value
            for field, value in (
                (
                    "event_type",
                    constraints.source_event_type
                    if constraints.source_event_type in _EVENT_TYPES
                    else None,
                ),
                ("class_uid", constraints.class_uid),
                ("entity_type", constraints.entity_type),
                ("status_id", constraints.status_id),
                ("start_ms", constraints.start_ms),
                ("end_ms", constraints.end_ms),
                (
                    "role",
                    constraints.relationship_role
                    if constraints.relationship_role in RELATIONSHIP_TARGETS
                    else None,
                ),
            )
            if value is not None
        }
    for assessment in reasoning.assessments:
        for ref in (
            *assessment.supporting_evidence,
            *assessment.contradicting_evidence,
        ):
            refs[_identity(ref)] = ref
    statements = {
        h.hypothesis_id: h.statement
        for h in reasoning.hypotheses
        if not (_SECRET.search(h.statement) or _GRAPH_ID.search(h.statement))
    }
    for group in objective_refs.values():
        for ref in group:
            refs.setdefault(_identity(ref), ref)
    objective_refs = {
        key: tuple(dict.fromkeys(_identity(ref) for ref in group))
        for key, group in objective_refs.items()
    }
    retrieved_counts = {
        key: dict(Counter(kind for _, kind, _ in group))
        for key, group in objective_refs.items()
    }

    exact_aggregates = {
        ref: objective.exact_count
        for objective in coverage
        if objective.exact_count is not None
        for ref in objective_refs[objective.stage, objective.objective_id]
        if ref[1] == "aggregations"
    }
    rows = {}
    endpoints = {}
    dns_names = {}
    observed_entities = {}

    def evidence_row(ref):
        execution = by_stage.get(ref.stage)
        return (
            getattr(execution.evidence_set, ref.kind).get(ref.key)
            if execution
            else None
        )

    for key, ref in tuple(refs.items()):
        row = evidence_row(ref)
        if row is None:
            raise ContextError("UNRESOLVED_EVIDENCE")
        if ref.kind == "aggregations":
            if key not in exact_aggregates:
                continue
            if (
                row.get("complete") is not True
                or row.get("count") != exact_aggregates[key]
            ):
                raise ContextError("AGGREGATE_COUNT_MISMATCH")
        if ref.kind in _PUBLIC_KINDS and (
            safe := _safe_row(ref.kind, row, for_response=for_response)
        ):
            rows[key] = safe
            if ref.kind == "correlations":
                links = (
                    ("seed", "events", row.get("seed_record_id")),
                    ("match", "events", row.get("matched_record_id")),
                )
            elif ref.kind in ("relationships", "observations"):
                entity_id = (
                    row.get("entity_id")
                    if ref.kind == "relationships"
                    else row["observation"].get("entity_id")
                    if safe.get("identity_status") == "RESOLVED_OBSERVED_LABEL"
                    else None
                )
                links = (
                    ("event", "events", row.get("record_id")),
                    ("entity", "entities", entity_id),
                )
                targets = RELATIONSHIP_TARGETS.get(safe["role"], ())
                if isinstance(entity_id, str) and len(targets) == 1:
                    observed_entities[key] = (next(iter(targets)), entity_id)
            else:
                links = ()
            for label, kind, identifier in links:
                if not isinstance(identifier, str):
                    continue
                target = StageEvidenceRef(stage=ref.stage, kind=kind, key=identifier)
                neighbor = evidence_row(target)
                if neighbor is not None and (
                    projection := _safe_row(kind, neighbor, for_response=for_response)
                ):
                    target_key = _identity(target)
                    refs.setdefault(target_key, target)
                    rows.setdefault(target_key, projection)
                    endpoints.setdefault(key, {})[label] = target_key

    for key in rows:
        if rows[key].get("event_type") != "dns":
            continue
        props = evidence_row(refs[key])["props"]
        if (
            isinstance(name := props.get("dns_query_name"), str)
            and 0 < len(name) <= 253
        ):
            scope = (
                props.get("sensor_scope")
                if props.get("scope_status") == "VERIFIED_REPLAY_SCOPE"
                else None
            )
            dns_names[key] = (scope if isinstance(scope, str) and scope else key, name)

    limitations = ["CLOUD_PROJECTION_OMITS_IDENTIFIERS_AND_FREE_TEXT_EVIDENCE"]
    if reasoning.status == "PARTIAL" or any(
        o.status is not ExecutionStatus.COMPLETE for o in coverage
    ):
        limitations.append("RETRIEVAL_INCOMPLETE")
    if reasoning.stages:
        limitations.append("NO_SESSION_SNAPSHOT")

    # The backend retains the original question. A suspicious question is withheld in full.
    question = reasoning.query.request.question
    private_question = (
        _SECRET.search(question) is not None or _GRAPH_ID.search(question) is not None
    )
    if private_question:
        limitations.append("QUESTION_WITHHELD")
    codes = {}
    objective_numbers = {key: i for i, key in enumerate(objective_refs, 1)}
    group_rows = {}
    selected_groups = {}
    source_aliases = {}
    for o in coverage:
        key = (o.stage, o.objective_id)
        field = group_fields[key]
        selected_groups[key] = []
        group_rows[key] = []
        for group in o.groups:
            value, count = group.get("value"), group.get("count")
            if "value" not in group or type(count) is not int:
                continue
            if (
                field == "source_id"
                and isinstance(value, str)
                and re.fullmatch(
                    r"[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}",
                    value,
                )
            ):
                value = source_aliases.setdefault(
                    value, f"SOURCE_{len(source_aliases) + 1:02}"
                )
            elif not (
                value is None
                or type(value) is int
                or isinstance(value, str)
                and value in _EVENT_TYPES | {"VERIFIED_REPLAY_SCOPE", "MISSING_SCOPE"}
            ):
                continue
            group_rows[key].append({"value": value, "count": count})

    scope = {
        "sources": "selected" if trust.selected_source_id else "authorized",
        "scope_selected": trust.selected_scope is not None,
    }
    if time := reasoning.query.request.time:
        scope.update(time.model_dump(mode="json", exclude_none=True))

    def payload(truncated: bool):
        def aliases(group):
            return list(
                dict.fromkeys(
                    codes[_identity(ref)] for ref in group if _identity(ref) in codes
                )
            )

        evidence = {}
        private_refs = {}
        alias_counts = Counter()

        def alias(prefix, identity):
            key = (prefix, identity)
            if key not in private_refs:
                alias_counts[prefix] += 1
                private_refs[key] = f"{prefix}_{alias_counts[prefix]:02}"
            return private_refs[key]

        for key, code in codes.items():
            ref = refs[key]
            evidence[code] = (
                {"kind": ref.kind, **rows[key]}
                if for_response
                else {"kind": ref.kind, "stage": ref.stage, **rows[key]}
            )
            if ref.kind == "entities":
                evidence[code]["entity_ref"] = alias(
                    _ENTITY_PREFIX[rows[key]["entity_type"]], ref.key
                )
            if key in observed_entities:
                entity_type, identifier = observed_entities[key]
                evidence[code]["entity_ref"] = alias(
                    _ENTITY_PREFIX[entity_type], identifier
                )
            if key in dns_names:
                evidence[code]["dns_name_ref"] = alias("DNS_NAME", dns_names[key])
            for name, target in endpoints.get(key, {}).items():
                if target in codes:
                    evidence[code][name] = codes[target]

        objectives = []
        for o in coverage:
            key = (o.stage, o.objective_id)
            cited = [codes[ref] for ref in objective_refs[key] if ref in codes]
            item = {
                "retrieved_evidence": retrieved_counts[key],
                "cloud_evidence": dict(
                    Counter(evidence[code]["kind"] for code in cited)
                ),
                "citations": cited,
            }
            if for_response:
                item.update(
                    output=o.output, complete=o.status is ExecutionStatus.COMPLETE
                )
                if o.exact_count is not None:
                    item["exact_count"] = o.exact_count
                if o.exists is not None:
                    item["exists"] = o.exists
                if o.uncovered_seeds:
                    item["uncovered_seeds"] = o.uncovered_seeds
            else:
                item.update(
                    o.model_dump(mode="json", exclude={"objective_id", "groups"}),
                    objective=objective_numbers[key],
                )
            if criteria.get(key):
                item["criteria"] = criteria[key]
            if o.groups or isinstance(group_fields[key], str):
                item.update(
                    {
                        "groups": selected_groups[key],
                        "groups_retrieved": len(o.groups),
                    }
                )
                if (
                    isinstance(group_fields[key], str)
                    and group_fields[key] in _GROUP_FIELDS
                ):
                    item["group_by"] = group_fields[key]
            objectives.append(item)
        projected = {
            "mode": mode,
            "question": "" if private_question else question,
            "context_truncated": truncated,
            "limitations": limitations + (["CONTEXT_TRUNCATED"] if truncated else []),
            "objectives": objectives,
            "evidence": evidence,
        }
        if not for_response:
            projected["retrieval_status"] = reasoning.status
        else:
            projected["scope"] = scope
        if mode is Mode.INVESTIGATION:
            projected["hypotheses"] = [
                {
                    "id": a.hypothesis_id,
                    "status": a.status,
                    "coverage": a.retrieval_coverage,
                    **(
                        {"statement": statements[a.hypothesis_id]}
                        if a.hypothesis_id in statements
                        else {}
                    ),
                    "conditions": [
                        condition.model_dump(mode="json") for condition in a.conditions
                    ],
                    "missing": [
                        m
                        for m in a.missing_evidence
                        if re.fullmatch(r"[A-Z0-9_]{1,80}", m)
                    ],
                    "citations": aliases(a.supporting_evidence),
                    "contradicting_citations": aliases(a.contradicting_evidence),
                }
                for a in reasoning.assessments
            ]
            if for_response:
                assessed = {a.hypothesis_id for a in reasoning.assessments}
                projected["hypotheses"].extend(
                    {"id": h.hypothesis_id, "statement": statements[h.hypothesis_id]}
                    for h in reasoning.hypotheses
                    if h.hypothesis_id not in assessed and h.hypothesis_id in statements
                )
        return projected

    def admit(key):
        if key in codes:
            return True
        if len(codes) >= max_evidence:
            return False
        codes[key] = f"E{len(codes) + 1}"
        if measure(mode, payload(True)) > max_input_bytes:
            codes.pop(key)
            return False
        return True

    truncated = False
    aggregates = (
        tuple(key for key in exact_aggregates if key in rows)
        if any(group_rows.values())
        else ()
    )
    result = None
    fits = False
    if for_response:
        # Measure the bounded batch first. Use exact incremental checks if it does not fit.
        ranked = dict.fromkeys(aggregates)
        for key in rows:
            ranked[key] = None
            ranked.update(dict.fromkeys(endpoints.get(key, {}).values()))
        codes.update(
            (key, f"E{i}")
            for i, key in enumerate(list(ranked)[: max(0, max_evidence)], 1)
        )
        selected_groups.update(group_rows)
        candidate = payload(len(codes) < len(ranked))
        fits = measure(mode, candidate) <= max_input_bytes
        if fits:
            result = candidate
            truncated = candidate["context_truncated"]
        else:
            codes.clear()
            selected_groups = {key: [] for key in group_rows}
    if result is None:
        for key in aggregates:
            if not admit(key):
                truncated = True
        for key, groups in group_rows.items():
            for group in groups:
                selected_groups[key].append(group)
                if measure(mode, payload(True)) > max_input_bytes:
                    selected_groups[key].pop()
                    truncated = True
                    break
        for key in rows:
            if not admit(key):
                truncated = True
                break
            for target in endpoints.get(key, {}).values():
                if not admit(target):
                    truncated = True
                    break
        result = payload(truncated)
        fits = measure(mode, result) <= max_input_bytes
    if truncated:
        limitations.append("CONTEXT_TRUNCATED")
    if not fits:
        # Official results stay local when the provider payload cannot fit.
        codes.clear()
        result = {}
        truncated = True
        limitations.append("CONTEXT_BUDGET_EXCEEDED")
    return ResponseContext(
        question=question,
        mode=mode,
        payload=result,
        citations=tuple(
            Citation(code=code, reference=refs[key]) for key, code in codes.items()
        ),
        coverage=coverage,
        limitations=tuple(limitations),
        truncated=truncated,
    )
