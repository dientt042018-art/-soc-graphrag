import test from 'node:test';
import assert from 'node:assert/strict';
import { timelineRows, stamp, position } from '../src/features/graph-explorer/timeline.ts';

const event = (record_id, record_time_ms, time_kind) => ({ props: { record_id, record_time_ms, time_kind } });
test('timeline distinguishes missing, ties, duplicates and actual distances', () => {
  const result = timelineRows([event('b', 0), event('a', 0, 'END'), event('a', 0, 'END'), event('x')]);
  assert.deepEqual(result.known.map(e => e.props.record_id), ['a', 'b']);
  assert.equal(result.missing.length, 1);
  assert.equal(result.known[0].props.time_kind, 'END');
  for (const x of [result, timelineRows([]), timelineRows([event('s', 1)])]) assert.ok(x.end > x.start);
  assert.equal(position(3600000, 0, 3600000), 60 * position(60000, 0, 3600000));
});
test('display zone crosses midnight without changing the instant', () => {
  const ms = Date.UTC(2022, 0, 1, 18);
  assert.match(stamp(ms, 'UTC'), /2022-01-01/);
  assert.match(stamp(ms, 'Asia\/Ho_Chi_Minh'), /2022-01-02/);
});
