"""Paired shared-field and operation-specific schemas over one R1 adapter."""
import json

from redesign03b_query import FIELDS, SCHEMA, SYSTEM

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


def understand(client, question, authority, selection, arm):
    output = client.generate(SYSTEM, json.dumps({
        "question": question, "selection": selection,
        "trusted_time": [authority.start_ms, authority.end_ms],
    }, ensure_ascii=False), SCHEMA if arm == "A" else SPECIFIC)
    body = json.loads(output.text)
    if not isinstance(body, dict) or not isinstance(body.get("requests"), list) or not 1 <= len(body["requests"]) <= 8:
        raise ValueError("Invalid request envelope")
    return body["requests"], output.usage
