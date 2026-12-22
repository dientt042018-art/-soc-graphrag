import assert from 'node:assert/strict';
import test from 'node:test';
import { nodeSize, timelineLabel, timelinePositions } from '../src/shared/components/graph/graphLayouts.ts';

const event = (id, time) => ({ id, time, kind: 'Event', label: id });
const entity = { id: 'ip', kind: 'IPAddress', label: 'IP' };

test('orders older events and timestamp ties by ID in distinct slots', () => {
  const nodes = [event('c', 20), event('b', 10), event('a', 10), event('z'), event('y', NaN), entity];
  const positions = timelinePositions(nodes, [{ source: 'c', target: 'ip' }, { source: 'a', target: 'ip' }]);
  assert.ok(positions.get('a').x < positions.get('b').x && positions.get('b').x < positions.get('c').x);
  assert.notEqual(positions.get('z').y, positions.get('a').y);
  assert.notEqual(positions.get('z').x, positions.get('y').x);
  assert.ok(positions.get('ip').y < positions.get('a').y);
  assert.match(timelineLabel(event('z')), /Chưa rõ thời gian/);
});

test('makes entity nodes larger with bounded degree scaling', () => {
  assert.ok(nodeSize(entity, 1) > nodeSize(event('a'), 100));
  assert.ok(nodeSize(entity, 9) > nodeSize(entity, 1));
  assert.equal(nodeSize(entity, 1000), nodeSize(entity, 3000));
});
