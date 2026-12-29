import { graphElements } from "./graph-data.mjs";

const byId = id => document.getElementById(id);
const write = (id, value) => { byId(id).textContent = value ?? ""; };
const json = value => JSON.stringify(value, null, 2);
const eventFilters = byId("event-filters");
const entityFilters = byId("entity-filters");
const sources = new Set();
const entities = new Map();
let selection = null;
let searchRequest = null;
let searchVersion = 0;
let selectionVersion = 0;
let evidenceVersion = 0;
let correlationVersion = 0;

const graph = cytoscape({
  container: byId("graph-canvas"),
  minZoom: 0.12, maxZoom: 3,
  style: [
    { selector: "node", style: {
      label: "data(label)", color: "#dbeafe", "font-size": 11, "text-valign": "bottom",
      "text-margin-y": 7, "text-outline-color": "#101a2c", "text-outline-width": 2,
      "text-max-width": "112px", "text-wrap": "ellipsis", "background-color": "#399dea",
      width: 26, height: 26,
    } },
    { selector: 'node[kind = "entity"]', style: {
      "background-color": "#53d8ab", shape: "round-rectangle", width: 31, height: 22,
    } },
    { selector: "edge", style: {
      width: 1.4, "line-color": "#6385a8", "target-arrow-color": "#6385a8", "target-arrow-shape": "triangle",
      "curve-style": "bezier", label: "data(label)", "font-size": 8, color: "#b1c8df",
      "text-background-color": "#101a2c", "text-background-opacity": 1,
    } },
    { selector: "node:selected", style: { "border-width": 3, "border-color": "#eef8ff" } },
  ],
});

let identity;
const workspaceSession = new BroadcastChannel("soc-workspace-auth");
workspaceSession.onmessage = () => window.location.reload();

async function verifySession() {
  const response = await fetch("/api/explorer/session", { credentials: "same-origin", cache: "no-store" });
  const next = response.ok ? (await response.json()).csrf_token : null;
  if (identity && identity !== next) window.location.reload();
  if (!next || (identity && identity !== next)) {
    throw new Error("Sign in through the Workspace on this host to use Explorer.");
  }
  identity = next;
  return next;
}

window.setInterval(() => { if (identity) void verifySession().catch(() => {}); }, 30000);

async function query(operation) {
  const csrf = await verifySession();
  const response = await fetch("/api/explorer", {
    method: "POST", credentials: "same-origin",
    headers: { "Content-Type": "application/json", "X-CSRF-Token": csrf }, body: JSON.stringify(operation),
  });
  if (response.status === 401) window.location.reload();
  if (!response.ok) throw new Error(`Request failed (${response.status})`);
  return response.json();
}

function outcome(bundle) {
  return [bundle.status, bundle.metadata.reason].filter(Boolean).join(" · ");
}

function guardFound(bundle) {
  if (bundle.status !== "FOUND") throw new Error(outcome(bundle));
  return bundle;
}

function addEvidence(data) {
  const knownNodes = new Set(graph.nodes().map(node => node.id()));
  const knownEdges = new Set(graph.edges().map(edge => edge.id()));
  const additions = graphElements(data, knownNodes, knownEdges);
  for (const row of data.entities) entities.set(row.props.entity_id, row);
  if (additions.length) {
    graph.add(additions);
    graph.layout({ name: "cose", animate: false, padding: 65, randomize: true }).run();
  }
  byId("graph-empty").hidden = graph.nodes().length > 0;
  write("graph-count", `${graph.nodes().length} nodes · ${graph.edges().length} relationships`);
}

function showGraphAlert(message) {
  write("graph-alert", message);
  byId("graph-alert").hidden = !message;
}

function inputValues(fieldset) {
  return Object.fromEntries([...fieldset.querySelectorAll("[name]")]
    .filter(input => input.value.trim())
    .map(input => [input.name, input.value.trim()]));
}

function requestForForm() {
  if (byId("search-kind").value === "entity") {
    return { operation: "FindEntities", ...inputValues(entityFilters), limit: 20, offset: 0 };
  }
  const filters = inputValues(eventFilters);
  for (const name of ["start_ms", "end_ms"]) {
    if (filters[name]) filters[name] = new Date(filters[name]).getTime();
  }
  if (filters.class_uid) filters.class_uid = Number(filters.class_uid);
  if ((filters.observed_account || filters.observed_ip) && !(filters.scope || filters.source_id)) {
    throw new Error("Choose a source ID or verified scope for observed-value search.");
  }
  return { operation: "FindEvents", filters, limit: 20, offset: 0 };
}

function rememberSource(props) {
  if (!props.source_id || sources.has(props.source_id)) return;
  sources.add(props.source_id);
  const option = document.createElement("option");
  option.value = props.source_id;
  byId("known-sources").append(option);
}

function resultRow(row, kind) {
  const props = row.props;
  const item = document.createElement("li");
  const button = document.createElement("button");
  button.type = "button";
  const label = document.createElement("strong");
  const context = document.createElement("span");
  if (kind === "event") {
    label.textContent = props.source_event_type;
    context.textContent = props.record_time_ms == null ? "No event time" :
      new Date(props.record_time_ms).toLocaleString();
    button.dataset.recordId = props.record_id;
    rememberSource(props);
    button.addEventListener("click", () => selectEvent(props.record_id));
  } else {
    label.textContent = props.identity_value;
    context.textContent = props.entity_type;
    button.addEventListener("click", () => selectEntity(row));
  }
  button.append(label, context);
  item.append(button);
  return item;
}

async function showPage(request) {
  const version = ++searchVersion;
  searchRequest = request;
  byId("results").replaceChildren();
  byId("next").disabled = byId("previous").disabled = true;
  write("search-status", "Loading…");
  write("result-title", request.operation === "ExpandEntity" ? "Connected Events" : "Results");
  write("page", `Page ${Math.floor(request.offset / request.limit) + 1}`);
  try {
    const bundle = await query(request);
    if (version !== searchVersion) return;
    write("search-status", outcome(bundle));
    const kind = request.operation === "FindEntities" ? "entity" : "event";
    if (["FOUND", "PARTIAL"].includes(bundle.status)) {
      const rows = kind === "entity" ? bundle.data.entities : bundle.data.events;
      byId("results").replaceChildren(...rows.map(row => resultRow(row, kind)));
    }
    byId("previous").disabled = request.offset === 0;
    byId("next").disabled = bundle.metadata.next_offset == null;
    searchRequest = { ...request, next: bundle.metadata.next_offset };
  } catch (error) {
    if (version === searchVersion) write("search-status", error.message);
  }
}

function select(kind, id, title) {
  selectionVersion++;
  selection = { kind, id };
  write("selection-title", title);
  write("selection-id", id);
  for (const field of ["properties", "normalized", "raw", "trace", "correlations", "inspect-status"]) {
    write(field, "");
  }
  write("validation", "Load evidence to see validation.");
  write("trace-status", "Lineage has not been checked.");
  for (const details of document.querySelectorAll(".inspector details")) details.open = false;
  byId("raw-ordinal").value = 0;
  byId("related-entities").replaceChildren();
  byId("properties-section").hidden = true;
  byId("entity-actions").hidden = kind !== "entity";
  byId("evidence-actions").hidden = true;
  graph.nodes().unselect();
  graph.getElementById(id).select();
  showGraphAlert("");
  return selectionVersion;
}

async function selectEvent(id) {
  const version = select("event", id, "Event");
  write("inspect-status", "Loading…");
  try {
    const bundle = guardFound(await query({ operation: "GetEvent", record_id: id }));
    if (version !== selectionVersion) return;
    write("selection-title", bundle.data.events[0].props.source_event_type);
    write("inspect-status", outcome(bundle));
    write("properties", json({
      event: bundle.data.events[0], entities: bundle.data.entities,
      relationships: bundle.data.relationships, observations: bundle.data.observations,
      provenance: bundle.provenance,
    }));
    byId("properties-section").hidden = false;
    byId("evidence-actions").hidden = false;
    byId("related-entities").replaceChildren(...bundle.data.entities.map(row => resultRow(row, "entity")));
    try {
      addEvidence(bundle.data);
      graph.getElementById(id).select();
    } catch (error) {
      showGraphAlert(error.message);
    }
  } catch (error) {
    if (version === selectionVersion) write("inspect-status", error.message);
  }
}

function selectEntity(row) {
  const props = row.props;
  select("entity", props.entity_id, props.identity_value);
  write("properties", json(row));
  byId("properties-section").hidden = false;
}

function rawText(raw) {
  const bytes = Uint8Array.from(atob(raw.payload), character => character.charCodeAt(0));
  try {
    return new TextDecoder("utf-8", { fatal: true, ignoreBOM: true }).decode(bytes);
  } catch {
    return `Base64 (${raw.payload_size_bytes} bytes)\n${raw.payload}`;
  }
}

async function inspect(rawOrdinal) {
  const version = selectionVersion;
  const call = ++evidenceVersion;
  const request = { operation: "InspectEvidence", record_id: selection.id };
  if (rawOrdinal !== undefined) request.raw_ordinal = rawOrdinal;
  write("raw", "");
  write("inspect-status", "Checking evidence…");
  try {
    const bundle = await query(request);
    if (version !== selectionVersion || call !== evidenceVersion) return;
    write("inspect-status", outcome(bundle));
    const { traceability, normalized, raw } = bundle.data;
    write("validation", normalized?.validation_status ?? "Unavailable");
    write("trace-status", traceability?.status ?? "Unavailable");
    write("normalized", normalized?.payload_json);
    write("trace", traceability ? json({ traceability, provenance: bundle.provenance }) : "");
    byId("normalized-section").open = Boolean(normalized);
    byId("trace-section").open = Boolean(traceability);
    if (rawOrdinal !== undefined && raw) write("raw", rawText(raw));
  } catch (error) {
    if (version === selectionVersion && call === evidenceVersion) write("inspect-status", error.message);
  }
}

byId("search-kind").addEventListener("change", () => {
  const entity = byId("search-kind").value === "entity";
  eventFilters.hidden = entity;
  entityFilters.hidden = !entity;
});
byId("search").addEventListener("submit", event => {
  event.preventDefault();
  try { void showPage(requestForForm()); } catch (error) { write("search-status", error.message); }
});
function goToPage(offset) {
  if (offset == null) return;
  const { next, ...request } = searchRequest;
  void showPage({ ...request, offset });
}
byId("previous").addEventListener("click", () => goToPage(Math.max(0, searchRequest.offset - 20)));
byId("next").addEventListener("click", () => goToPage(searchRequest.next));
byId("expand").addEventListener("click", () => {
  void showPage({ operation: "ExpandEntity", entity_id: selection.id, limit: 20, offset: 0 });
});
byId("inspect").addEventListener("click", () => { void inspect(); });
byId("load-raw").addEventListener("click", () => {
  const input = byId("raw-ordinal");
  if (input.value !== "" && input.reportValidity()) void inspect(input.valueAsNumber);
});
byId("correlate").addEventListener("click", async () => {
  const version = selectionVersion;
  const call = ++correlationVersion;
  write("correlations", "Loading…");
  try {
    const bundle = await query({ operation: "CorrelateEvent", record_id: selection.id, rule: byId("rule").value });
    if (version === selectionVersion && call === correlationVersion) {
      write("correlations", json({ status: bundle.status, reason: bundle.metadata.reason,
        correlation_status: bundle.metadata.correlation_status, matches: bundle.data.correlations }));
    }
  } catch (error) {
    if (version === selectionVersion && call === correlationVersion) write("correlations", error.message);
  }
});
byId("fit").addEventListener("click", () => { if (graph.elements().length) graph.fit(65); });
byId("clear").addEventListener("click", () => {
  graph.elements().remove();
  entities.clear();
  addEvidence({ events: [], entities: [], relationships: [] });
  select(null, "", "No selection");
});
graph.on("tap", "node", ({ target }) => {
  if (target.data("kind") === "event") void selectEvent(target.id());
  else selectEntity(entities.get(target.id()));
});
