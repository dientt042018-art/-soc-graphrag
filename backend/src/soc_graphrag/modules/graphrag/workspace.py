"""Serialize the experimental projection into the Workspace public response."""
from time import perf_counter

from soc_graphrag.modules.auth.models import principal_context
from soc_graphrag.core.llm_config import LLMSettings
from soc_graphrag.infrastructure.llm import DeepSeekClient

from .archive import grant
from .response_generation.generation import answer_from_evidence
from .service import run


def workspace(runtime, request, *, supplementary=False, client=None, analyze=False):
    started = perf_counter()
    result = run(runtime, request, client or DeepSeekClient(LLMSettings()), supplementary=supplementary,
                 analyze=analyze)
    projection = result["projection"]
    sections = projection["sections"]
    refs, evidence, objectives, coverage = {}, {}, [], []
    events, entities, edges, stages = {}, {}, {}, []
    kinds = {"event": "events", "entity": "entities", "pair": "correlations",
             "physical_path": "relationships", "aggregate": "aggregations"}

    def index(value):
        if isinstance(value, list):
            for child in value:
                index(child)
        elif isinstance(value, dict):
            code = value.get("citation")
            if code in projection["citations"]:
                pointer = projection["citations"][code]
                key = pointer.get("id") or code
                ref = {"stage": pointer["slot"][0] + 1, "kind": kinds[pointer["kind"]], "key": key}
                refs[code] = ref
                data = value
                if pointer["kind"] in ("event", "entity"):
                    data = {"labels": value["labels"], "props": {
                        field: item for field, item in value.items()
                        if field not in ("citation", "labels", "witness_events")
                    }}
                    nodes = events if pointer["kind"] == "event" else entities
                    nodes[key] = data
                elif pointer["kind"] == "physical_path":
                    for edge in value["edges"]:
                        edges[edge["props"]["rel_id"]] = edge
                evidence[(ref["stage"], ref["kind"], key)] = {"reference": ref, "data": data}
            for child in value.values():
                index(child)

    for number, section in enumerate(sections, 1):
        stages.append({"number": number, "status": section["status"], "plan": None,
                       "diagnostics": [section["reason"]] if section["reason"] else [], "steps": [
                           {"step_id": f"{number}.{offset}", "operation": output.get("operation", ""),
                            "status": output["status"],
                            "diagnostics": [output["reason"]] if output.get("reason") else []}
                           for offset, output in enumerate(section["outputs"], 1)
                       ]})
        for offset, output in enumerate(section["outputs"], 1):
            index(output)
            facts = []
            for row in [*output.get("rows", []), *output.get("matches", [])]:
                kind = projection["citations"][row["citation"]]["kind"]
                item = {**row, "kind": "events" if kind == "event" else kinds[kind]}
                if "event" in item:
                    item.pop("event")
                if "events" in item:
                    item.pop("events")
                facts.append(item)
            if output.get("exact") or "observed_count" in output:
                facts.append({"kind": "aggregate", "citation": output["citation"],
                              **{key: output[key] for key in ("count", "groups", "exists", "groups_truncated", "observed_count",
                                                             "distinct", "upstream_stage") if key in output}})
            label = f"{number}.{offset} {output.get('operation', '')}"
            coverage.append({"stage": 1, "objective_id": label,
                             "status": ("PARTIAL" if not output.get("complete") and
                                        output["status"] in ("COMPLETE", "EMPTY") else output["status"]),
                             "complete": output.get("complete", False),
                             "exact_count": output.get("count") if output.get("exact") else None,
                             "observed_count": output.get("observed_count"),
                             "exists": output.get("exists") if output.get("exact") else None,
                             "groups": output.get("groups", []),
                             "groups_truncated": output.get("groups_truncated", False),
                             "next_offset": output.get("next_offset"),
                             "uncovered_seeds": int(output.get("seed_coverage") == "UNCHECKED")})
            objectives.append({"stage": 1, "objective_id": f"{number}.{offset} {output.get('operation', '')}",
                               "criteria": output.get("parameters", {}), "facts": facts,
                               "retrieved_count": len(facts), "citations": [row["citation"] for row in facts],
                               "correlation_seeds": [{"record_id": output["seed_id"], "status": output["seed_coverage"],
                                                      "rule": output["parameters"]["rule"], "complete": output["complete"]}]
                               if "seed_coverage" in output else []})
    archive_grants = {
        key: grant(projection["authority"], item["props"])
        for key, item in events.items()
        if principal_context.get() and all(item["props"].get(field) for field in ("payload_sha256", "projection_fingerprint", "source_id"))
    }
    states = {section["status"] for section in sections}
    usable = states & {"COMPLETE", "EMPTY", "PARTIAL"}
    if usable:
        status = "COMPLETE" if states <= {"COMPLETE", "EMPTY"} else "PARTIAL"
    else:
        status = "CLARIFICATION" if states == {"CLARIFY"} else "FAILED" if "ERROR" in states else "BLOCKED"
    reasons = list(dict.fromkeys(
        reason for section in sections
        for reason in [section.get("reason"), *(output.get("reason") for output in section["outputs"])]
        if reason
    ))
    if result["follow_up_error"]:
        reasons.append(result["follow_up_error"])
    answer = projection.get("answer") or answer_from_evidence(projection, reasons)
    answer_error = projection.get("answer_error")
    metrics = {**result["metrics"], "latency_ms": round((perf_counter() - started) * 1000)}
    return {
        "contract_version": "soc.graphrag.workspace.v2", "effective_authority": projection["authority"], "status": status, "context": result["context"],
        "diagnostics": reasons, "metrics": metrics, "playbook": None, "stages": stages,
        "interpretation": {"status": status, "reason": None,
                           "clarification": answer if status == "CLARIFICATION" else None,
                           "provider_error": None, "objectives": []},
        "response": {"contract_version": "soc.response-generation.v2", "mode": request.mode, "status": status,
                     "retrieval_status": status, "answer": answer, "findings": [], "assessments": [],
                     "citations": [{"code": code, "reference": ref} for code, ref in refs.items()],
                     "objective_results": objectives, "coverage": coverage, "limitations": reasons,
                     "generation": {"llm_status": ("FALLBACK" if answer_error else
                                                   "COMPLETE" if projection.get("model_calls") else "NOT_RUN"),
                                    "error": answer_error, "validation": None,
                                    "context_sampled": projection.get("context_sampled", False)},
                     "http_activities": None, "fallback_reason": None},
        "evidence": list(evidence.values()), "evidence_limited": status == "PARTIAL" or any(
            not output.get("complete") for section in sections for output in section["outputs"]),
        "graph": {"events": list(events.values()), "entities": list(entities.values()),
                  "relationships": [edge for edge in edges.values()
                                    if edge["record_id"] in events and edge["entity_id"] in entities]},
        "experiment": {"archive_grants": archive_grants, "operations": result["operations"], "initial_operations": result["initial_operations"],
                       "follow_up_error": result["follow_up_error"], "sections": sections},
    }
