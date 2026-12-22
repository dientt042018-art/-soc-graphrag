import assert from 'node:assert/strict';
import test from 'node:test';
import { addEvidence, emptyGraph, removeNode } from '../src/features/graph-explorer/graphState.ts';

const event = id => ({ labels: ['Event'], props: { record_id: id } });
const entity = (id, scope) => ({ labels: ['Entity'], props: {
  entity_id: id, identity_scope: scope, identity_value: 'same-observed-value',
} });
const edge = (id, source, target) => ({
  record_id: source, entity_id: target, type: 'SOURCE_IP', props: { rel_id: id },
});

test('retains distinct scopes and deduplicates only full graph IDs', () => {
  const data = { events: [event('e')], entities: [entity('a', 'scope-a'), entity('b', 'scope-b')],
    relationships: [edge('a-1', 'e', 'a'), edge('a-2', 'e', 'a'), edge('b-1', 'e', 'b')] };
  const first = addEvidence(emptyGraph(), data);
  const replayed = addEvidence(first, data);
  assert.deepEqual([...replayed.nodes.keys()], ['e', 'a', 'b']);
  assert.deepEqual([...replayed.edges.keys()], ['a-1', 'a-2', 'b-1']);
});

test('relationship endpoints must exist and an invalid selection is atomic', () => {
  const graph = emptyGraph();
  assert.throws(() => addEvidence(graph, { events: [event('e')], entities: [],
    relationships: [edge('a-1', 'e', 'missing')] }), /endpoint/);
  assert.equal(graph.nodes.size, 0);
  assert.equal(graph.edges.size, 0);
});

test('accepts exactly 1000 nodes and 3000 edges, then rejects either overflow', () => {
  const graph = addEvidence(emptyGraph(), { events: [event('e')],
    entities: Array.from({ length: 999 }, (_, i) => entity(`n${i}`, 'scope')),
    relationships: Array.from({ length: 3000 }, (_, i) => edge(`r${i}`, 'e', 'n0')),
  });
  assert.equal(graph.nodes.size, 1000);
  assert.equal(graph.edges.size, 3000);
  assert.throws(() => addEvidence(graph, { events: [event('extra')], entities: [], relationships: [] }), /Vượt giới hạn/);
  assert.throws(() => addEvidence(graph, { events: [], entities: [], relationships: [edge('extra', 'e', 'n0')] }), /Vượt giới hạn/);
  assert.equal(graph.nodes.size, 1000);
  assert.equal(graph.edges.size, 3000);
});

test('removing a node removes only incident edges', () => {
  const original = addEvidence(emptyGraph(), { events: [event('e')], entities: [entity('a', 'x'), entity('b', 'x')],
    relationships: [edge('ra', 'e', 'a'), edge('rb', 'e', 'b')] });
  const updated = removeNode(original, 'a');
  assert.deepEqual([...updated.nodes.keys()], ['e', 'b']);
  assert.deepEqual([...updated.edges.keys()], ['rb']);
  assert.equal(original.edges.size, 2);
});
