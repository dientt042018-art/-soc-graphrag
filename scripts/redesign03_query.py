"""Direct operation selection for the experimental R1 reader."""
import json
from ipaddress import ip_address

from pydantic import BaseModel, ConfigDict, ValidationError
from redesign02b_retrieval import (
    Aggregate,
    Correlate,
    EntitySearch,
    Inspect,
    Search,
    Traverse,
)
from soc_graphrag.modules.graph_retrieval.graph import EventFilter
from soc_graphrag.modules.knowledge_graph.schema_v21 import SOURCE_TYPES

CLASSES = {"authentication": 3002, "network": 4001, "http": 4002, "dns_activity": 4003, "finding": 2004}
SUBTYPES = {value[1] for value in SOURCE_TYPES.values()}
OPERATIONS = ("search", "entities", "aggregate", "traverse", "correlate", "inspect", "clarify", "unsupported")
FIELDS = {
    "operation": {"type": "string", "enum": list(OPERATIONS)},
    **{name: {"type": "string"} for name in ("event", "ip", "account", "entity", "value", "group", "rule", "role", "reason")},
    **{name: {"type": "integer"} for name in ("status", "seed", "start_ms", "end_ms")},
    "exists": {"type": "boolean"},
}
SCHEMA = {"type": "object", "required": ["requests"], "properties": {"requests": {
    "type": "array", "items": {"type": "object", "properties": FIELDS, "required": ["operation"]},
}}}
SYSTEM = f"""Select R1 read operations for the user's SOC question.
Available event classes: {', '.join(CLASSES)}. Subtypes: {', '.join(sorted(SUBTYPES))}.
search finds events; aggregate counts events, tests exists, or groups by source_event_type.
Use account for an observed username, ip for an observed IP; never narrow an event class
to a subtype unless requested. Linux Audit account check uses user_acct; success status is 1,
failure 2. entities finds Account, Device, Domain or IPAddress using value.
traverse/inspect/correlate can use seed, a zero-based index of an earlier request.
Traverse uses observed_account, observed_device, source_ip or destination_ip.
Correlation uses alert_flow, dns_flow or ssh_audit, with an earlier search for seeds.
Correlation indicates canonical association and does not establish causality or session identity.
Return independent requests separately. Include an unsupported request for unsupported parts
(packet payload inference, endpoints, or filters that this vocabulary cannot represent).
Use clarify for ambiguity that affects results. Trusted time bounds are already applied.
Ask for time only if the question needs a different unresolved interval such as a shift.
Explicit epoch-millisecond bounds may narrow trusted time. Never emit authority or physical IDs.
Do not choose an arbitrary time, subtype, host, role or status. Request ordinal is not a graph ID.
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


def understand(client, question, authority):
    output = client.generate(SYSTEM, json.dumps({
        "question": question, "trusted_time": [authority.start_ms, authority.end_ms],
    }, ensure_ascii=False), SCHEMA)
    body = json.loads(output.text)
    if not isinstance(body, dict) or not isinstance(body.get("requests"), list) or not 1 <= len(body["requests"]) <= 8:
        raise ValueError("Invalid request envelope")
    return body["requests"], output.usage


def execute(raw, reader, earlier):
    try:
        request = Request.model_validate(raw)
        return execute_request(request, reader, earlier)
    except (ValidationError, ValueError, TypeError) as exc:
        return {"status": "INVALID_MODEL_OUTPUT", "reason": str(exc), "results": []}


def execute_request(request, reader, earlier):
    op = request.operation
    fields = {
        "search": {"event", "ip", "account", "status", "start_ms", "end_ms"},
        "aggregate": {"event", "ip", "account", "status", "start_ms", "end_ms", "group", "exists"},
        "entities": {"entity", "value"},
        "traverse": {"seed", "role"},
        "inspect": {"seed"},
        "correlate": {"seed", "rule"},
        "clarify": {"reason"},
        "unsupported": {"reason"},
    }
    if op not in fields or request.model_fields_set - fields[op] - {"operation"}:
        raise ValueError("Unexpected operation or fields")
    if op in ("clarify", "unsupported"):
        return {"status": op.upper(), "reason": request.reason, "results": []}
    if op in ("search", "aggregate"):
        if request.event and request.event not in SUBTYPES | CLASSES.keys():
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
        calls = [Search(filters) if op == "search" else Aggregate(filters, request.group, request.exists)]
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
            props = item["props"]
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
                calls.append(Traverse(record or entity, "out" if record else "in", roles[request.role]))
            else:
                raise ValueError("Incompatible dependency")
    results = [{"status": r.status, "data": r.data, "reason": r.limitation}
               for r in map(reader.run, calls)]
    statuses = {result["status"] for result in results}
    if request.seed is not None and earlier[request.seed]["status"] == "PARTIAL":
        status = "PARTIAL"
    elif statuses <= {"COMPLETE", "EMPTY"}:
        status = "COMPLETE" if "COMPLETE" in statuses else "EMPTY"
    else:
        status = next(iter(statuses)) if len(statuses) == 1 else "PARTIAL"
    return {"status": status, "results": results}
