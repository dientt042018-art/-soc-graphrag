import test from 'node:test';
import assert from 'node:assert/strict';
import { addEvidence, emptyGraph, removeNode } from '../src/features/graph-explorer/graphState.ts';

const event = (record_id, projection_fingerprint = 'v1') => ({ props: { record_id, projection_fingerprint } });
const entity = entity_id => ({ props: { entity_id, identity_scope: entity_id, identity_value: 'same', entity_type: 'IPAddress' } });
const edge = (rel_id, entity_id = 'a') => ({ props: { rel_id }, entity_id, record_id: 'e', type: 'SOURCE_IP' });
const data = { events: [event('e')], entities: [entity('a'), entity('b')], relationships: [edge('r')] };

test('canonical IDs are idempotent and equal values in distinct scopes stay separate', () => {
  const graph = addEvidence(addEvidence(emptyGraph(), data), data);
  assert.deepEqual([...graph.nodes.keys()], ['e', 'a', 'b']);
  assert.equal(graph.edges.size, 1);
  assert.equal(removeNode(graph, 'a').edges.size, 0);
  assert.equal(graph.edges.size, 1);
});

test('pin, identity, orphan and relationship conflicts roll back the whole batch', () => {
  const graph = addEvidence(emptyGraph(), data);
  for (const conflict of [
    { events: [event('new'), event('e', 'v2')] },
    { entities: [{ props: { ...entity('a').props, identity_scope: 'b' } }] },
    { relationships: [edge('other', 'missing')] },
    { relationships: [edge('r', 'b')] },
  ]) {
    assert.throws(() => addEvidence(graph, { ...data, events: [event('new')], ...conflict }));
    assert.deepEqual(graph, addEvidence(emptyGraph(), data));
  }
});

test('inclusive canvas limits, no partial insert on overflow', () => {
  const graph = addEvidence(emptyGraph(), {
    events: [event('e')], entities: [entity('a'), ...Array.from({ length: 998 }, (_, i) => entity(String(i)))],
    relationships: Array.from({ length: 3000 }, (_, i) => edge(String(i))),
  });
  assert.throws(() => addEvidence(graph, { events: [event('extra')], entities: [], relationships: [] }));
  assert.throws(() => addEvidence(graph, { events: [], entities: [], relationships: [edge('extra')] }));
  assert.deepEqual([graph.nodes.size, graph.edges.size], [1000, 3000]);
});

const pair = {
  seed_record_id: 'e', matched_record_id: 'audit', rule: 'EC.03-O', rule_version: '1',
  physical_edge: false, outcome: 'OBSERVATION_CANDIDATE', reason: 'fixture', fields: ['src_ip'],
  complete: true, coverage: 'RULE_RETRIEVED_CANDIDATES_ONLY',
};
const none = { events: [], entities: [], relationships: [] };

test('induced edge order, independent scopes and parallel occurrences', () => {
  const events = { ...none, events: data.events };
  const entities = { ...none, entities: data.entities };
  const merged = { ...data, relationships: [edge('r'), edge('r2')] };
  for (const initial of [none, events, entities]) {
    const result = addEvidence(addEvidence(emptyGraph(), initial), merged);
    assert.deepEqual([...result.edges.keys()], ['r', 'r2']);
    assert.equal(result.nodes.size, 3);
  }
});

test('overlay on existing nodes, idempotence, cleanup and rollback', () => {
  const graph = addEvidence(emptyGraph(), { ...data, events: [event('e'), event('audit')] });
  const linked = addEvidence(addEvidence(graph, none, [pair]), none, [pair]);
  assert.equal(linked.overlays.size, 1);
  assert.throws(() => addEvidence(linked, none, [{ ...pair, rule_version: '2' }]));
  assert.equal([...linked.overlays.values()][0].rule_version, '1');
  assert.equal(linked.edges.size, 1);
  assert.deepEqual(linked.nodes, graph.nodes);
  assert.equal(removeNode(linked, 'audit').overlays.size, 0);
  assert.equal(removeNode(linked, 'e').edges.size, 0);
  assert.throws(() => addEvidence(graph, none, [pair, { ...pair, matched_record_id: 'absent' }]));
  assert.equal(graph.overlays.size, 0);
  assert.throws(() => addEvidence(linked, {
    ...none, relationships: Array.from({ length: 2999 }, (_, i) => edge(String(i))),
  }));
  assert.equal(linked.edges.size, 1);
});
