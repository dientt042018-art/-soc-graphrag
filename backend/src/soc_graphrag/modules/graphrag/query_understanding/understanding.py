"""Direct operation selection for the experimental R1 reader."""
import json
from dataclasses import replace
from ipaddress import ip_address

from pydantic import BaseModel, ConfigDict, ValidationError

from soc_graphrag.modules.graphrag.graph_retrieval.graph import EventFilter
from soc_graphrag.modules.knowledge_graph.schema_v21 import SOURCE_TYPES

from ..graph_retrieval import (
    Aggregate,
    Correlate,
    EntitySearch,
    Inspect,
    Result,
    Search,
    Traverse,
)

CLASSES = {"authentication": 3002, "network": 4001, "http": 4002, "dns_activity": 4003, "finding": 2004}
SUBTYPES = {value[1] for value in SOURCE_TYPES.values()}
OPERATIONS = ("search", "entities", "aggregate", "traverse", "correlate", "inspect", "clarify", "unsupported")
ENDPOINTS = ("path_event", "path_entity", "correlation_seed", "correlation_match")
ENTITY_TYPES = ("Account", "Device", "Domain", "IPAddress")
FIELDS = {
    "operation": {"type": "string", "enum": list(OPERATIONS)},
    **{name: {"type": "string"} for name in ("event", "ip", "account", "entity", "value", "group", "rule", "role", "reason")},
    **{name: {"type": "integer"} for name in ("status", "seed", "start_ms", "end_ms")},
    **{name: {"type": "integer", "minimum": 0} for name in ("selected_seed", "source_ref", "scope_ref")},
    "exists": {"type": "boolean"},
    "endpoint": {"type": "string", "enum": list(ENDPOINTS), "description": (
        "Select an endpoint from the output of the earlier request identified by seed. "
        "Omit for Search, EntitySearch, or filtered Traverse items. Use path_event/path_entity "
        "only after physical Traverse and correlation_seed/correlation_match only after Correlate."
    )},
    "entity": {"type": "string", "enum": list(ENTITY_TYPES)},
    "distinct": {"type": "string", "enum": ["entity", "pair"]},
}
UPSTREAM_AGGREGATE = ("seed", "distinct")
CONTEXT_FILTERS = ("source_ref", "scope_ref")
TRAVERSE_FILTERS = ("event", "status", "start_ms", "end_ms", *CONTEXT_FILTERS)
FILTERS = (*TRAVERSE_FILTERS, "ip", "account")
SEED_FIELDS = ("seed", "selected_seed", "endpoint")
PARAMETERS = {
    "search": (FILTERS, ()),
    "aggregate": (FILTERS + ("group", "exists") + UPSTREAM_AGGREGATE, ()),
    "entities": (("entity", "value"), ("entity",)),
    "traverse": ((*SEED_FIELDS, "role", *TRAVERSE_FILTERS), ("role",)),
    "correlate": ((*SEED_FIELDS, "rule"), ("rule",)),
    "inspect": (SEED_FIELDS, ()),
    "clarify": (("reason",), ("reason",)),
    "unsupported": (("reason",), ("reason",)),
}
SPECIFIC = {
    "type": "object",
    "required": ["requests"],
    "properties": {"requests": {"type": "array", "items": {"anyOf": [
        {
            "type": "object",
            "properties": {"operation": {"type": "string", "enum": [operation]},
                           **{field: FIELDS[field] for field in fields
                              if operation != "aggregate" or field not in UPSTREAM_AGGREGATE}},
            "required": ["operation", *required],
            "additionalProperties": False,
            **({"not": {"required": ["group", "exists"], "properties": {"exists": {"enum": [True]}}}}
               if operation == "aggregate" else {}),
            **({"oneOf": [
                {"required": ["seed"], "not": {"required": ["selected_seed"]}},
                {"required": ["selected_seed"], "not": {"anyOf": [{"required": ["seed"]}, {"required": ["endpoint"]}]}},
            ]} if operation in ("traverse", "correlate", "inspect") else {}),
        }
        for operation, (fields, required) in PARAMETERS.items()
    ] + [{
        "type": "object", "additionalProperties": False,
        "properties": {"operation": {"type": "string", "enum": ["aggregate"]},
                       **{field: FIELDS[field] for field in UPSTREAM_AGGREGATE}},
        "required": ["operation", *UPSTREAM_AGGREGATE],
    }]}}},
}


SYSTEM = f"""Choose the smallest sequence of R1 operations that supplies the evidence requested. Use independent requests for independent questions. Follow physical paths for graph relationships and canonical rules for matching observations. A shared observed username or IP does not establish a shared scoped identity or a canonical match.

- search lists Event occurrences. Filter by event, observed account or ip, status, and absolute time. Use it for activity attributed to an observed value, including login records naming an account. A supplied value alone does not require EntitySearch. A page may be incomplete.
- entities discovers scoped Account, Device, Domain, or IPAddress identities by type and optional value. Use it for identity discovery, scope comparison, or activity tied to specific identities. An Event witness does not guarantee access to that identity. For activities of a scoped Account, traverse with observed_account and the requested Event filter.
- traverse follows a physical relationship. Roles: observed_account, observed_device, source_ip, destination_ip. Any event, status, time, source_ref or scope_ref filter requires an Entity seed and yields Event items. Without these filters traversal returns physical paths from an Event or Entity. Do not use network_activity as a traversal selector.
- correlate evaluates candidate matches from an Event. Use alert_flow for alert, dns_flow for DNS, ssh_audit for successful SSH. Independent searches and physical edges do not establish canonical matches. An SSH–Audit candidate does not establish a common session. Incomplete checking does not establish absence.
- inspect reads verified projection details of a selected Event or Entity when those details are requested. It cannot provide unavailable raw data or rule configuration.
- aggregate counts Events, tests existence, or groups by source_event_type with search filters. Do not group an existence check. For upstream distinct counts use only seed and distinct: entity for entities or physical paths, pair for correlate. Partial evidence yields an observed count. An exact upstream count covers that set only.

For a dependent request, read seed as the zero-based ordinal of an earlier request. The optional endpoint selects from that earlier request's output. It never describes what the current request will return.
- Earlier search, entities, or traverse with filters: direct items. Omit endpoint.
- Earlier traverse without filters: physical paths. Select path_event for its Event or path_entity for its scoped Entity.
- Earlier correlate: canonical pairs. Select correlation_seed for the initiating Event or correlation_match for verified matched Events.
Traverse and Inspect accept Event or Entity. Correlate needs an Event of the rule's required subtype. Upstream aggregate takes only seed and distinct, without endpoint. Runtime resolves IDs, checks authority, deduplicates and retains provenance.

Example: search at index 0, then traverse(seed=0, role=source_ip) at index 1, then inspect(seed=1, endpoint=path_entity).
Example: search DNS at index 0, then correlate(seed=0, rule=dns_flow) at index 1, then inspect(seed=1, endpoint=correlation_match).
Inspect and Aggregate are terminal results. Never use either result as a seed for a later operation.
For a reference such as "this alert", "this account", or "these events", use the verified selection objects.
Use selected_seed for the zero-based selected object, without seed or endpoint. It supports Inspect,
Traverse, or Correlate when the object type is compatible. Use separate requests for multiple selected
objects when needed. Selection does not filter unrelated operations. If the reference is missing or ambiguous, clarify.

Classes: {', '.join(CLASSES)}. Exact subtypes: {', '.join(sorted(SUBTYPES))}. Use alert for network alerts, flow for flows, and network_activity for alert + DNS + flow in Search or Aggregate. Authentication includes successful SSH (ssh_login_accepted) and Linux Audit (user_auth, user_acct, user_start). Status 1 denotes success and 2 failure when requested and meaningful.

Use trusted source, host and time selection as given. Resolve explicit source or host/sensor conditions from the permitted labels in selection. Use source_ref and scope_ref as zero-based indexes into sources and scopes for Search, independent Aggregate, or filtered Entity Traverse. Apply conditions per request and keep distinct branches for source comparisons. Never guess an index. Add absolute time bounds only within trusted time. Clarify missing or ambiguous names, time anchors and shift calendars. If a condition is outside authority or cannot be represented by the operation, emit unsupported for that part. Do not silently drop conditions. Omit unused fields and never emit physical IDs, authority or Cypher.
"""

class Request(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    operation: str
    event: str | None = None
    ip: str | None = None
    account: str | None = None
    entity: str | None = None
    value: str | None = None
    group: str | None = None
    rule: str | None = None
    role: str | None = None
    reason: str | None = None
    status: int | None = None
    seed: int | None = None
    selected_seed: int | None = None
    source_ref: int | None = None
    scope_ref: int | None = None
    endpoint: str | None = None
    distinct: str | None = None
    start_ms: int | None = None
    end_ms: int | None = None
    exists: bool = False


def understand(generate, question, authority, selection, *, follow_up=None):
    output = generate(SYSTEM, json.dumps({
        "question": question, "selection": selection,
        "trusted_time": [authority.start_ms, authority.end_ms],
        **({"follow_up": follow_up} if follow_up is not None else {}),
    }, ensure_ascii=False), SPECIFIC)
    body = json.loads(output.text)
    if not isinstance(body, dict) or not isinstance(body.get("requests"), list) or not 1 <= len(body["requests"]) <= 8:
        raise ValueError("Invalid request envelope")
    return body["requests"], output.usage


def execute(raw, reader, earlier, *, selected=()):
    try:
        request = Request.model_validate(raw)
        if request.operation not in PARAMETERS or any(getattr(request, field) is None for field in PARAMETERS[request.operation][1]):
            raise ValueError("Missing required operation field")
        result = execute_request(request, reader, earlier, selected)
        return {**result, "operation": request.operation, "physical": request.operation == "traverse"
                and not request.model_fields_set & set(TRAVERSE_FILTERS)}
    except (ValidationError, ValueError, TypeError) as exc:
        return {"status": "INVALID_MODEL_OUTPUT", "reason": str(exc), "results": []}


def execute_request(request, reader, earlier, selected=()):
    op = request.operation
    if op not in PARAMETERS or request.model_fields_set - set(PARAMETERS[op][0]) - {"operation"}:
        raise ValueError("Unexpected operation or fields")
    if "endpoint" in request.model_fields_set and request.endpoint not in ENDPOINTS:
        raise ValueError("Unknown endpoint selector")
    if request.group and request.exists:
        raise ValueError("GROUPED_EXISTS")
    if op == "aggregate" and request.model_fields_set & set(UPSTREAM_AGGREGATE):
        if request.model_fields_set != {"operation", *UPSTREAM_AGGREGATE}:
            raise ValueError("Distinct aggregation requires only seed and distinct")
        return aggregate_upstream(request, reader, earlier)
    if op in ("clarify", "unsupported"):
        return {"status": op.upper(), "reason": request.reason, "results": []}
    if op in ("search", "aggregate", "traverse"):
        if request.event and request.event not in SUBTYPES | CLASSES.keys() | {"network_activity"}:
            raise ValueError("Unknown event type")
        if request.group not in (None, "source_event_type"):
            raise ValueError("Unsupported grouping")
        if request.ip:
            ip_address(request.ip)
        if request.start_ms is not None and request.end_ms is not None and request.start_ms > request.end_ms:
            raise ValueError("Inverted time")
        if any(value is not None and not reader.authority.start_ms <= value <= reader.authority.end_ms
               for value in (request.start_ms, request.end_ms)):
            raise ValueError("QUERY_TIME_OUTSIDE_AUTHORITY")
        source, scope = None, None
        for field in CONTEXT_FILTERS:
            if field not in request.model_fields_set:
                continue
            ref = getattr(request, field)
            permitted = reader.authority.sources if field == "source_ref" else reader.authority.scopes
            if ref is None or not 0 <= ref < len(permitted):
                raise ValueError("UNKNOWN_QUERY_CONTEXT_REFERENCE")
            if field == "source_ref":
                source = permitted[ref]
            else:
                scope = permitted[ref]
        filters = EventFilter(
            class_uid=CLASSES.get(request.event),
            source_event_type=request.event if request.event in SUBTYPES else None,
            observed_ip=request.ip, observed_account=request.account,
            status_id=request.status, start_ms=request.start_ms, end_ms=request.end_ms,
            source_id=source, scope=scope,
        )
    if op in ("search", "aggregate"):
        selectors = [filters]
        if request.event == "network_activity":
            selectors = [replace(filters, source_event_type=subtype) for subtype in ("alert", "dns", "flow")]
        calls = [Search(selector) if op == "search" else Aggregate(selector, request.group, request.exists)
                 for selector in selectors]
    elif op == "entities":
        if request.entity not in ENTITY_TYPES:
            raise ValueError("Unsupported entity type")
        calls = [EntitySearch(request.entity, request.value)]
    else:
        if "selected_seed" in request.model_fields_set:
            if (request.model_fields_set & {"seed", "endpoint"} or request.selected_seed is None
                    or not 0 <= request.selected_seed < len(selected)):
                raise ValueError("INVALID_SELECTED_SEED")
            items = [selected[request.selected_seed]]
        else:
            if request.seed is None or not 0 <= request.seed < len(earlier):
                raise ValueError("Missing earlier seed")
            upstream = earlier[request.seed]
            items = dependency_items(upstream, request.endpoint)
        if not items:
            return {"status": {"EMPTY": "NO_SEEDS", "PARTIAL": "PARTIAL"}.get(
                        upstream["status"], "INCOMPLETE_DEPENDENCY"),
                    "results": []}
        calls, seen = [], set()
        restricted = False
        for record, entity, scope in items:
            if entity and request.endpoint == "path_entity" and scope not in reader.authority.scopes:
                restricted = True
                continue
            if (record, entity) in seen:
                continue
            seen.add((record, entity))
            if op == "inspect" and (record or entity):
                calls.append(Inspect(record or entity, "event" if record else "entity"))
            elif op == "correlate" and record:
                rules = {"alert_flow": "EC.01", "dns_flow": "EC.02", "ssh_audit": "EC.03-O"}
                if request.rule not in rules:
                    raise ValueError("Unsupported rule")
                calls.append(Correlate(record, rules[request.rule]))
            elif op == "traverse" and (record or entity):
                roles = {"observed_account": "HAS_ACCOUNT", "observed_device": "OBSERVED_ON",
                         "source_ip": "SOURCE_IP", "destination_ip": "DESTINATION_IP"}
                if request.role not in roles:
                    raise ValueError("Unsupported role")
                if request.model_fields_set & set(TRAVERSE_FILTERS):
                    if not entity or request.event == "network_activity":
                        raise ValueError("Filtered traversal requires an Entity and one event selector")
                    calls.append(Traverse(entity, "in", roles[request.role], event_filter=filters))
                else:
                    calls.append(Traverse(record or entity, "out" if record else "in", roles[request.role]))
            else:
                raise ValueError("Incompatible dependency")
        if restricted and not calls:
            return {"status": "DENIED", "reason": "ENDPOINT_SCOPE", "results": []}
    results = [{"status": r.status, "data": r.data, "reason": r.limitation}
               for r in map(reader.run, calls)]
    statuses = {result["status"] for result in results}
    if op == "aggregate" and request.event == "network_activity" and statuses <= {"EMPTY", "COMPLETE"}:
        data = {"count": sum(result["data"]["count"] for result in results),
                "groups": [group for result in results for group in result["data"]["groups"]]}
        if request.exists:
            data["exists"] = bool(data["count"])
        results = [{"status": "COMPLETE" if data["count"] else "EMPTY", "data": data, "reason": None}]
    if request.seed is not None and (earlier[request.seed]["status"] == "PARTIAL" or restricted):
        status = "PARTIAL"
    elif statuses <= {"COMPLETE", "EMPTY"}:
        status = "COMPLETE" if "COMPLETE" in statuses else "EMPTY"
    else:
        status = next(iter(statuses)) if len(statuses) == 1 else "PARTIAL"
    return {"status": status, "results": results}


def dependency_items(upstream, endpoint):
    operation = upstream.get("operation")
    physical = upstream.get("physical", False)
    selectors = (("path_event", "path_entity") if physical else
                 ("correlation_seed", "correlation_match") if operation == "correlate" else (None,))
    if endpoint not in selectors:
        raise ValueError("Endpoint selector does not match upstream output")
    items = []
    for result in upstream["results"]:
        if result["status"] not in ("COMPLETE", "EMPTY", "PARTIAL"):
            continue
        data = result["data"]
        if endpoint == "correlation_seed":
            rows = [data.get("seed", {})]
        elif endpoint == "correlation_match":
            rows = [match["event"] for match in data.get("matches", [])]
        elif endpoint == "path_event":
            rows = [row["evidence"][0] for row in data.get("items", [])]
        elif endpoint == "path_entity":
            rows = [row["entity"] for row in data.get("items", [])]
        else:
            rows = data.get("items", [])
        for row in rows:
            props = row.get("props", {})
            if "record_id" in props or "entity_id" in props:
                items.append((props.get("record_id"), props.get("entity_id"), props.get("identity_scope")))
    return items


def aggregate_upstream(request, reader, earlier):
    if request.seed is None or not 0 <= request.seed < len(earlier):
        raise ValueError("Missing earlier seed")
    upstream = earlier[request.seed]
    complete = upstream["status"] in ("COMPLETE", "EMPTY")
    if not complete and upstream["status"] != "PARTIAL":
        return {"status": "INCOMPLETE_DEPENDENCY", "results": []}
    if request.distinct == "entity" and (upstream["operation"] == "entities" or upstream["physical"]):
        items = dependency_items(upstream, "path_entity" if upstream["physical"] else None)
        keys = {entity for _, entity, scope in items if entity and scope in reader.authority.scopes}
        complete = complete and all(scope in reader.authority.scopes for _, _, scope in items)
    elif request.distinct == "pair" and upstream["operation"] == "correlate":
        keys = set()
        for result in upstream["results"]:
            if result["status"] not in ("COMPLETE", "PARTIAL"):
                continue
            data = result["data"]
            seed = data.get("seed", {}).get("props", {}).get("record_id")
            for match in data.get("matches", []):
                destination = match["event"]["props"]["record_id"]
                rule = data.get("rule")
                version = data.get("rule_version")
                if seed and destination and rule and version:
                    keys.add((rule, version, seed, destination))
                else:
                    complete = False
    else:
        raise ValueError("Incompatible distinct dependency")
    status = ("COMPLETE" if keys else "EMPTY") if complete else "PARTIAL"
    reason = None if complete else "UPSTREAM_COVERAGE"
    data = {"count": len(keys), "groups": [], "complete": complete}
    reader.results.append(Result(Aggregate(EventFilter(), upstream=request.seed, distinct=request.distinct),
                                 status, data, reader.authority, reason))
    return {"status": status, "results": [{"status": status, "data": data, "reason": reason}]}
