"""Direct operation selection for the experimental R1 reader."""
import json
from dataclasses import replace
from ipaddress import ip_address

from pydantic import BaseModel, ConfigDict, ValidationError

from soc_graphrag.modules.graph_retrieval.graph import EventFilter
from soc_graphrag.modules.knowledge_graph.schema_v21 import SOURCE_TYPES

from ..graph_retrieval import (
    Aggregate,
    Correlate,
    EntitySearch,
    Inspect,
    Search,
    Traverse,
)

CLASSES = {"authentication": 3002, "network": 4001, "http": 4002, "dns_activity": 4003, "finding": 2004}
SUBTYPES = {value[1] for value in SOURCE_TYPES.values()}
OPERATIONS = ("search", "entities", "aggregate", "traverse", "correlate", "inspect", "clarify", "unsupported")
FIELDS = {
    "operation": {"type": "string", "enum": list(OPERATIONS)},
    **{name: {"type": "string"} for name in ("event", "ip", "account", "entity", "value", "group", "rule", "role", "reason")},
    **{name: {"type": "integer"} for name in ("status", "seed", "start_ms", "end_ms")},
    "exists": {"type": "boolean"},
}
FILTERS = ("event", "ip", "account", "status", "start_ms", "end_ms")
PARAMETERS = {
    "search": (FILTERS, ()),
    "aggregate": (FILTERS + ("group", "exists"), ()),
    "entities": (("entity", "value"), ("entity",)),
    "traverse": (("seed", "role", "event", "status", "start_ms", "end_ms"), ("seed", "role")),
    "correlate": (("seed", "rule"), ("seed", "rule")),
    "inspect": (("seed",), ("seed",)),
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
                           **{field: FIELDS[field] for field in fields}},
            "required": ["operation", *required],
            "additionalProperties": False,
        }
        for operation, (fields, required) in PARAMETERS.items()
    ]}}},
}


SYSTEM = f"""Select R1 operations for a SOC question. A request list may contain independent parts.
Ground selectors in these projected classes: {', '.join(CLASSES)}. Exact subtypes: {', '.join(sorted(SUBTYPES))}.
Alert/cảnh báo is alert, not finding. Flow/luồng is flow, not all network activity.
For all supported network activity use event=network_activity (alert + dns + flow).
Authentication includes SSH and Linux Audit. SSH accepted is ssh_login_accepted.
Linux Audit includes user_auth (authentication), user_acct (account checks), user_start (session starts).
Use status=1 for success, status=2 for failure when explicitly requested and meaningful.
An observed username is the account filter on events. A scoped identity is entities(entity=Account,value=username).
For events of specific identities, first select entities, then traverse with seed and role observed_account
and the requested event subtype or class. Do not replace this with a loose username search.
Search lists events, aggregate counts/tests exists/groups by source_event_type, entities lists identities.
Traverse reads physical relationships; role is observed_account, observed_device, source_ip or destination_ip.
Inspect reads projection details. Correlate uses an earlier Event search and rule alert_flow, dns_flow or ssh_audit.
Even when a question asks why records are related or what remains unverified, retrieve seeds and apply the rule.
An SSH–Audit match is an observation candidate, not proof of a common session.
Two independent searches do not verify a correlation. Seeds are zero-based earlier request indices only.
Use the supplied trusted selection, including its source/host labels and time, whenever the question refers to it.
A source or host name already covered by the selected single source/host needs no extra field.
If a narrower scope or unavailable payload is requested and cannot be expressed, emit unsupported for that part.
When no separate time is requested, use the trusted time. Explicit absolute bounds may narrow it.
A relative range requires an available anchor and operational calendar. For a shift, or a relative reference
without enough information, clarify even if trusted time exists. Do not substitute the entire selection.
Never output authority or physical IDs. Omit unused fields. Preserve independent supported requests.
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


def execute(raw, reader, earlier):
    try:
        request = Request.model_validate(raw)
        if request.operation not in PARAMETERS or any(getattr(request, field) is None for field in PARAMETERS[request.operation][1]):
            raise ValueError("Missing required operation field")
        return execute_request(request, reader, earlier)
    except (ValidationError, ValueError, TypeError) as exc:
        return {"status": "INVALID_MODEL_OUTPUT", "reason": str(exc), "results": []}


def execute_request(request, reader, earlier):
    op = request.operation
    fields = {
        "search": {"event", "ip", "account", "status", "start_ms", "end_ms"},
        "aggregate": {"event", "ip", "account", "status", "start_ms", "end_ms", "group", "exists"},
        "entities": {"entity", "value"},
        "traverse": {"seed", "role", "event", "status", "start_ms", "end_ms"},
        "inspect": {"seed"},
        "correlate": {"seed", "rule"},
        "clarify": {"reason"},
        "unsupported": {"reason"},
    }
    if op not in fields or request.model_fields_set - fields[op] - {"operation"}:
        raise ValueError("Unexpected operation or fields")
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
        filters = EventFilter(
            class_uid=CLASSES.get(request.event),
            source_event_type=request.event if request.event in SUBTYPES else None,
            observed_ip=request.ip, observed_account=request.account,
            status_id=request.status, start_ms=request.start_ms, end_ms=request.end_ms,
        )
    if op in ("search", "aggregate"):
        selectors = [filters]
        if request.event == "network_activity":
            selectors = [replace(filters, source_event_type=subtype) for subtype in ("alert", "dns", "flow")]
        calls = [Search(selector) if op == "search" else Aggregate(selector, request.group, request.exists)
                 for selector in selectors]
    elif op == "entities":
        if request.entity not in ("Account", "Device", "Domain", "IPAddress"):
            raise ValueError("Unsupported entity type")
        calls = [EntitySearch(request.entity, request.value)]
    else:
        if request.seed is None or not 0 <= request.seed < len(earlier):
            raise ValueError("Missing earlier seed")
        upstream = earlier[request.seed]
        items = [item for result in upstream["results"] for item in result["data"].get("items", [])]
        if not items:
            return {"status": "NO_SEEDS" if upstream["status"] == "EMPTY" else "INCOMPLETE_DEPENDENCY",
                    "results": []}
        calls = []
        for item in items:
            props = item.get("props", {})
            record = props.get("record_id")
            entity = props.get("entity_id")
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
                if request.model_fields_set & {"event", "status", "start_ms", "end_ms"}:
                    if not entity or request.event == "network_activity":
                        raise ValueError("Filtered traversal requires an Entity and one event selector")
                    calls.append(Traverse(entity, "in", roles[request.role], event_filter=filters))
                else:
                    calls.append(Traverse(record or entity, "out" if record else "in", roles[request.role]))
            else:
                raise ValueError("Incompatible dependency")
    results = [{"status": r.status, "data": r.data, "reason": r.limitation}
               for r in map(reader.run, calls)]
    statuses = {result["status"] for result in results}
    if op == "aggregate" and request.event == "network_activity" and statuses <= {"EMPTY", "COMPLETE"}:
        data = {"count": sum(result["data"]["count"] for result in results),
                "groups": [group for result in results for group in result["data"]["groups"]]}
        if request.exists:
            data["exists"] = bool(data["count"])
        results = [{"status": "COMPLETE" if data["count"] else "EMPTY", "data": data, "reason": None}]
    if request.seed is not None and earlier[request.seed]["status"] == "PARTIAL":
        status = "PARTIAL"
    elif statuses <= {"COMPLETE", "EMPTY"}:
        status = "COMPLETE" if "COMPLETE" in statuses else "EMPTY"
    else:
        status = next(iter(statuses)) if len(statuses) == 1 else "PARTIAL"
    return {"status": status, "results": results}
