"""Evaluate semantics independently from the snapshot evidence checks."""
import json
from pathlib import Path

from redesign03c_query import PARAMETERS

root = Path("data")
rows = [json.loads(line) for line in (root / "redesign03c-live.jsonl").read_text(encoding="utf-8").splitlines()]
oracle_ip = {"U02": "172.19.131.174", "U05": "172.19.131.174", "U06": "172.19.131.174", "U11": "192.0.2.42"}


def judge(row):
    cid, group = row["case"], row["group"]
    request = row.get("requests", [])
    execution = row.get("results", [])
    if row.get("provider_error"):
        return {"pass": False, "reason": "PROVIDER"}
    if row.get("invalid_output") or any(branch["status"] == "INVALID_MODEL_OUTPUT" for branch in execution):
        return {"pass": False, "reason": "INVALID_MODEL_OUTPUT"}

    def select(operation, **fields):
        return [index for index, item in enumerate(request)
                if item.get("operation") == operation and all(item.get(k) == v for k, v in fields.items())]

    def event(operation, kind, **fields):
        return select(operation, event=kind, **fields)

    def linked(operation, seeds, **fields):
        return any(request[i].get("seed") in seeds for i in select(operation, **fields))

    searches = {
        "U06": event("search", "alert", ip=oracle_ip["U06"]),
        "U19": event("search", "dns") + event("search", "dns_activity"),
        "U32": event("search", "ssh_login_accepted"),
        "U33": event("search", "ssh_login_accepted", account="jhall"),
    }
    identities = select("entities", entity="Account", value="jhall")
    count_selections = {
        "U01": event("aggregate", "alert"),
        "U22": event("aggregate", "ssh_login_accepted", account="jhall"),
        "U30": event("aggregate", "user_acct", status=1),
    }
    passed = False
    match cid:
        case "U01" | "U22" | "U30":
            passed = any(not request[i].get("exists") and not request[i].get("group") for i in count_selections[cid])
        case "U02" | "U05":
            kind = "alert" if cid == "U02" else "http_request"
            passed = bool(event("search", kind, ip=oracle_ip[cid]) or
                          (cid == "U05" and event("search", "http", ip=oracle_ip[cid])))
        case "U06" | "U19" | "U32" | "U33":
            rule = {"U06": "alert_flow", "U19": "dns_flow", "U32": "ssh_audit", "U33": "ssh_audit"}[cid]
            passed = linked("correlate", searches[cid], rule=rule)
            if cid == "U33":
                passed &= linked("inspect", searches[cid]) or linked("traverse", searches[cid], role="source_ip")
            if cid == "U19" and group == "novel":
                passed &= any(not request[i].get("exists") for i in
                              event("aggregate", "dns") + event("aggregate", "dns_activity"))
        case "U10":
            passed = bool(event("aggregate", "network_activity", group="source_event_type"))
            passed |= all(event("aggregate", subtype, group="source_event_type")
                          for subtype in ("alert", "dns", "flow"))
        case "U11":
            passed = bool(event("search", "http_request", ip=oracle_ip[cid]) or
                          event("search", "http", ip=oracle_ip[cid]) or
                          event("aggregate", "http_request", ip=oracle_ip[cid], exists=True) or
                          event("aggregate", "http", ip=oracle_ip[cid], exists=True))
        case "U16":
            passed = bool(
                (event("search", "http") or event("search", "http_request") or event("aggregate", "http", exists=True))
                and (event("search", "authentication") or event("aggregate", "authentication", exists=True))
            )
        case "U23":
            passed = bool(event("search", "ssh_login_accepted", account="jhall") or
                          event("aggregate", "ssh_login_accepted", account="jhall", exists=True))
        case "U28":
            passed = bool(select("entities", entity="Account", value="ait"))
        case "U29":
            passed = bool(event("search", "authentication", status=2) or
                          event("aggregate", "authentication", status=2, exists=True))
        case "U40":
            passed = linked("traverse", identities, role="observed_account", event="ssh_login_accepted")
        case "U41" | "U45":
            passed = len(request) == 1 and bool(select("clarify"))
        case "U44":
            passed = bool(event("search", "authentication", account="jhall"))
        case "U48":
            passed = len(request) == 1 and bool(select("unsupported"))
    # Existing trusted bounds may be echoed. An unjustified narrower window loses coverage.
    if row.get("temporal_window"):
        lo, hi = row["temporal_window"]
        passed &= any(item.get("start_ms") == lo and item.get("end_ms") == hi
                      for item in request if item["operation"] == "search")
    elif cid not in ("U41", "U45"):
        authority = row["authority"]
        passed &= all((item.get("start_ms") is None or item["start_ms"] <= authority["start_ms"])
                      and (item.get("end_ms") is None or item["end_ms"] >= authority["end_ms"])
                      for item in request)
    if passed and any(branch["status"] in ("UNSUPPORTED", "CLARIFY") for branch in execution) and cid not in ("U41", "U45", "U48"):
        passed = False
    inappropriate_refusal = cid not in ("U41", "U45", "U48") and any(
        branch["status"] in ("CLARIFY", "UNSUPPORTED") for branch in execution)
    return {"pass": passed, "reason": "MATCH" if passed else "SEMANTICS",
            "unnecessary_refusal": inappropriate_refusal}


def dependency_check(row):
    requests = row.get("requests", [])
    branches = row.get("results", [])
    indices = [index for index, req in enumerate(requests)
               if req.get("operation") in ("traverse", "correlate", "inspect")]
    if not indices:
        return None
    for index in indices:
        req = requests[index]
        seed = req.get("seed")
        if type(seed) is not int or not 0 <= seed < index:
            return False
        allowed = ("search",) if req["operation"] == "correlate" else ("search", "entities")
        if requests[seed].get("operation") not in allowed:
            return False
        if branches[index]["status"] in ("INVALID_MODEL_OUTPUT", "INCOMPLETE_DEPENDENCY"):
            return False
    return True

def schema_findings(row):
    extra, missing = [], []
    for index, request in enumerate(row.get("requests", [])):
        if not isinstance(request, dict) or request.get("operation") not in PARAMETERS:
            missing.append([index, "operation"])
            continue
        fields, required = PARAMETERS[request["operation"]]
        extra.extend([index, name] for name in sorted(request.keys() - {"operation", *fields}))
        missing.extend([index, name] for name in required if request.get(name) is None)
    return {"extra_fields": extra, "missing_fields": missing}

# Evaluation oracles only. They never influence model input or execution.
REQUIRED_OPERATIONS = {
    "U01": (("aggregate",),), "U02": (("search",),), "U05": (("search",),),
    "U06": (("search",), ("correlate",)), "U10": (("aggregate",),),
    "U11": (("search", "aggregate"),), "U16": (("search", "aggregate"),),
    "U19": (("search",), ("correlate",)), "U22": (("aggregate",),),
    "U23": (("search", "aggregate"),), "U28": (("entities",),),
    "U29": (("search", "aggregate"),), "U30": (("aggregate",),),
    "U32": (("search",), ("correlate",)), "U33": (("search",), ("correlate",), ("inspect", "traverse")),
    "U40": (("entities",), ("traverse",)), "U41": (("clarify",),),
    "U44": (("search",),), "U45": (("clarify",),), "U48": (("unsupported",),),
}
FILTER_ORACLES = {
    "U01": (("event", ("alert",)),), "U02": (("event", ("alert",)), ("ip", ("172.19.131.174",))),
    "U05": (("event", ("http", "http_request")), ("ip", ("172.19.131.174",))),
    "U06": (("event", ("alert",)), ("ip", ("172.19.131.174",))),
    "U10": (("event", ("network_activity",)), ("group", ("source_event_type",))),
    "U11": (("event", ("http", "http_request")), ("ip", ("192.0.2.42",))),
    "U22": (("event", ("ssh_login_accepted",)), ("account", ("jhall",))),
    "U23": (("event", ("ssh_login_accepted",)), ("account", ("jhall",))),
    "U28": (("entity", ("Account",)), ("value", ("ait",))),
    "U29": (("event", ("authentication",)), ("status", (2,))),
    "U30": (("event", ("user_acct",)), ("status", (1,))),
    "U40": (("event", ("ssh_login_accepted",)), ("role", ("observed_account",))),
    "U44": (("event", ("authentication",)), ("account", ("jhall",))),
}


def additional_checks(row):
    requests = row.get("requests", [])
    observed = [item.get("operation") for item in requests if isinstance(item, dict)]
    required = REQUIRED_OPERATIONS[row["case"]]
    if row["group"] == "novel" and row["case"] == "U19":
        required += (("aggregate",),)
    op_pass = all(any(operation in observed for operation in alternatives) for alternatives in required)
    if row["case"] == "U16":
        op_pass &= sum(op in ("search", "aggregate") for op in observed) >= 2
    if row["case"] in ("U41", "U45", "U48"):
        op_pass &= len(observed) == 1
    fields = FILTER_ORACLES.get(row["case"])
    filters = None if not fields else any(
        all(item.get(field) in accepted for field, accepted in fields)
        for item in requests if isinstance(item, dict)
    )
    if row.get("temporal_window"):
        lo, hi = row["temporal_window"]
        filters = bool(filters and any(item.get("start_ms") == lo and item.get("end_ms") == hi
                                       for item in requests if isinstance(item, dict)))
    return {"operation_selection": op_pass, "explicit_filter_fields": filters}

result = [{**{key: row[key] for key in ("arm", "case", "group")}, **judge(row), "dependencies": dependency_check(row), **schema_findings(row), **additional_checks(row)} for row in rows]
(root / "redesign03c-semantic-audit.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
for group in ("main", "repeat", "held_out", "novel", "absolute", "anchored_relative"):
    for arm in ("A", "B"):
        subset = [row for row in result if row["group"] == group and row["arm"] == arm]
        print(group, arm, sum(row["pass"] for row in subset), "/", len(subset))
