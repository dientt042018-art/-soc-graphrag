"""Experimental GraphRAG coordinator."""
from dataclasses import asdict, replace
from types import SimpleNamespace

from soc_graphrag.infrastructure.llm import DeepSeekClient, LLMError

from .graph_retrieval import Authority, Inspect, Retrieval
from .query_understanding import execute, understand
from .response_generation import Branch, generate, redact


def run(runtime, request, client, *, supplementary=False, analyze=False):
    context = runtime.catalog.resolve(request)
    env = next(item for item in runtime.catalog.environments if item.id == context.environment_id)
    selected_sources = [source for source in env.sources if (
        source.id == context.selected_source_id if context.selected_source_id
        else context.allow_all_sources or source.id in context.allowed_source_ids
    )]
    authority = Authority(
        str(context.graph_target_id), str(env.id),
        tuple(str(source.id) for source in selected_sources),
        (context.selected_scope,) if context.selected_scope else context.allowed_scopes,
        request.time.start_ms if request.time and request.time.start_ms is not None else 0,
        request.time.end_ms if request.time and request.time.end_ms is not None else 2**53 - 1,
    )
    reader = Retrieval(runtime.sync, authority)
    selection = {"environment": env.name, "sources": [source.name for source in selected_sources],
                 "scopes": [scope.rsplit(":", 2)[-2:] for scope in authority.scopes],
                 "source_scope_refs": [
                     [index for index, scope in enumerate(authority.scopes) if scope in getattr(source, "scopes", ())]
                     for source in selected_sources
                 ]}
    earlier, branches, operations, usage = [], [], [], []
    selected = []
    follow_error = None

    def call_model(system, text, schema):
        if isinstance(client, DeepSeekClient):
            return client.generate(system, text, schema, timeout_seconds=reader.remaining_seconds())
        return client.generate(system, text, schema)

    def retrieve(raw):
        start = len(reader.results)
        summary = execute(raw, reader, earlier, selected=selected)
        earlier.append(summary)
        # Preserve the verified union aggregate emitted by QU's direct dispatcher.
        results = reader.results[start:]
        if len(results) > 1 and len(summary["results"]) == 1:
            merged = summary["results"][0]
            results = [replace(results[0], operation=replace(results[0].operation, filters=replace(results[0].operation.filters, source_event_type=None)), status=merged["status"], data={**merged["data"], "complete": True})]
        branches.append(Branch(summary["status"], tuple(results), summary.get("reason")))
        operations.append(raw)

    descriptions, verified = [], []
    for reference in getattr(request, "selected_objects", ()):
        result = reader.run(Inspect(reference.id, reference.kind))
        if result.status in ("PARTIAL", "ERROR"):
            branches.append(Branch(result.status, reason=result.limitation))
            break
        props = result.data.get(reference.kind, {}).get("props", {})
        if (result.status != "COMPLETE" or not props
                or (reference.kind == "event" and props.get("projection_fingerprint") != reference.projection_fingerprint)
                or (reference.kind == "entity" and props.get("identity_scope") not in authority.scopes)):
            branches.append(Branch("DENIED", reason="SELECTED_OBJECT_UNAVAILABLE"))
            break
        selected.append((props.get("record_id"), props.get("entity_id"), props.get("identity_scope")))
        verified.append(props)
        descriptors = {key: props[key] for key in (
            "source_event_type", "record_time_ms", "account_label", "src_ip", "dst_ip",
            "entity_type", "identity_value",
        ) if key in props}
        if props.get("source_id") in authority.sources:
            descriptors["source_ref"] = authority.sources.index(props["source_id"])
        scopes = {props.get(field) for field in ("host_scope", "sensor_scope", "account_observation_scope", "identity_scope")}
        descriptions.append({"kind": reference.kind, **descriptors, "scope_refs": [
            index for index, scope in enumerate(authority.scopes) if scope in scopes
        ]})
    if descriptions:
        selection["selected_objects"] = descriptions
    initial = []
    if not branches:
        try:
            initial, tokens = understand(call_model, redact(request.question), authority, redact(selection))
        except (LLMError, ValueError, TypeError) as exc:
            branches.append(Branch("ERROR", reason=exc.code.value if isinstance(exc, LLMError) else "INVALID_MODEL_OUTPUT"))
            usage.append(asdict(exc.usage) if isinstance(exc, LLMError) else {})
        else:
            usage.append(asdict(tokens))
            for raw in initial:
                retrieve(raw)

    seeds = [index for index, (operation, branch) in enumerate(zip(operations, branches, strict=False))
             if isinstance(operation, dict) and operation.get("operation") == "search"
             and operation.get("event") in ("alert", "dns", "ssh_login_accepted")
             and branch.status == "COMPLETE"
             and not any(operation.get(field) is not None for field in ("start_ms", "end_ms"))
             and any(result.data.get("items") for result in branch.results)]
    initial_size = len(operations)
    initial_reads = dict(reader.reads)
    if (supplementary and request.mode == "INVESTIGATION" and seeds and reader.calls > 0
            and sum(reader.reads.values()) < reader.max_reads and reader.remaining_seconds() > 1
            and all(branch.status in ("COMPLETE", "EMPTY") for branch in branches)
            and not any(item.get("operation") == "correlate" for item in operations)):
        summaries = [{"status": branch.status, "event_count": sum(
            1 for result in branch.results
            for item in result.data.get("items", []) if "record_id" in item.get("props", {})
        )} for branch in branches]
        try:
            extra, tokens = understand(call_model, redact(request.question), authority, redact(selection), follow_up=redact({
                "instruction": "Return a correlation only if explicitly needed to answer the question; otherwise return unsupported.",
                "operations": operations, "results": summaries, "eligible_seed_indices": seeds,
            }))
            usage.append(asdict(tokens))
            expected = {"alert": "alert_flow", "dns": "dns_flow", "ssh_login_accepted": "ssh_audit"}
            if len(extra) == 1 and isinstance(extra[0], dict):
                candidate = extra[0]
                seed = candidate.get("seed")
                if (candidate.get("operation") == "correlate" and type(seed) is int and seed in seeds
                        and candidate.get("rule") == expected[initial[seed]["event"]]):
                    retrieve(candidate)
                    # Additional matches can be published, but cannot certify the original intent.
        except (LLMError, ValueError, TypeError) as exc:
            usage.append(asdict(exc.usage) if isinstance(exc, LLMError) else {})
            follow_error = exc.code.value if isinstance(exc, LLMError) else "INVALID_MODEL_OUTPUT"

    response = generate(request.question, tuple(branches), authority, analyze=analyze,
                        client=SimpleNamespace(generate=call_model) if analyze else None,
                        selected=verified, source_labels={str(source.id): source.name for source in selected_sources})
    if response.get("model_calls"):
        usage.append(response.get("usage", {}))
    return {"context": context, "projection": response, "operations": redact(operations),
            "metrics": {"llm_calls": len(usage), "neo4j_reads": reader.reads["neo4j"],
                        "sqlite_ack_reads": reader.reads["sqlite"],
                        **{field: sum(item.get(field) or 0 for item in usage)
                           for field in ("input_tokens", "output_tokens", "total_tokens")},
                        **{field: (sum(item.get(field) or 0 for item in usage)
                                      if any(item.get(field) is not None for item in usage) else None)
                           for field in ("reasoning_tokens", "cached_input_tokens")}},
            "initial_operations": initial_size, "initial_reads": initial_reads, "follow_up_error": follow_error}
