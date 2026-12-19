import assert from "node:assert/strict";
import test from "node:test";

import { graphElements, NODE_LIMIT, RELATIONSHIP_LIMIT } from "../graph-explorer/graph-data.mjs";

const event = id => ({ props: { record_id: id, source_event_type: "alert" } });
const entity = id => ({ props: { entity_id: id, entity_type: "IPAddress", identity_value: "192.0.2.1" } });
const edge = (id, source, target) => ({
  props: { rel_id: id }, record_id: source, entity_id: target, type: "SOURCE_IP",
});

test("keeps exact IDs even for identical observed values and only uses supplied edges", () => {
  const actual = graphElements({
    events: [event("event")],
    entities: [entity("a"), entity("b")],
    relationships: [edge("rel", "event", "b")],
    correlations: [{ seed_record_id: "event", matched_record_id: "elsewhere" }],
  }, new Set(), new Set());
  assert.deepEqual(actual.map(row => row.data.id), ["event", "a", "b", "rel"]);
  assert.equal(actual.at(-1).data.target, "b");
});

test("expansion summaries do not add any relationship", () => {
  const actual = graphElements({ events: [event("event")], entities: [], relationships: [] },
    new Set(["entity"]), new Set());
  assert.deepEqual(actual.map(row => row.group), ["nodes"]);
});

test("reuses existing IDs and rejects missing endpoints", () => {
  const data = { events: [event("event")], entities: [entity("a")], relationships: [edge("rel", "event", "a")] };
  assert.deepEqual(graphElements(data, new Set(["event", "a"]), new Set(["rel"])), []);
  assert.throws(() => graphElements({ ...data, entities: [] }, new Set(), new Set()), /endpoint/);
});

test("accepts exactly the node limit and rejects a larger selection atomically", () => {
  const nodes = [...Array(NODE_LIMIT)].map((_, i) => event(String(i)));
  const data = { events: nodes, entities: [], relationships: [] };
  assert.equal(graphElements(data, new Set(), new Set()).length, NODE_LIMIT);
  const existing = new Set(["existing"]);
  assert.throws(() => graphElements(data, existing, new Set()), /100 nodes/);
  assert.deepEqual([...existing], ["existing"]);
});

test("rejects more than 200 relationships without truncation", () => {
  const relationships = [...Array(RELATIONSHIP_LIMIT + 1)].map((_, i) => edge(String(i), "event", "a"));
  assert.throws(() => graphElements({ events: [event("event")], entities: [entity("a")], relationships },
    new Set(), new Set()), /200 relationships/);
});
