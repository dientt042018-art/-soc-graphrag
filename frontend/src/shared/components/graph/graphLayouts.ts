import type { GraphCanvasEdge, GraphCanvasNode } from './graphTypes';

const step = 124;
const validTime = (time: number | undefined): time is number =>
  typeof time === 'number' && Number.isFinite(time) && Math.abs(time) <= 8.64e15;

export function timelinePositions(nodes: GraphCanvasNode[], edges: GraphCanvasEdge[]) {
  const position = new Map<string, { x: number; y: number }>();
  const events = nodes.filter(node => node.kind === 'Event');
  const dated = events.filter(node => validTime(node.time)).sort((a, b) =>
    (a.time ?? 0) - (b.time ?? 0) || a.id.localeCompare(b.id));
  const unknown = events.filter(node => !validTime(node.time)).sort((a, b) => a.id.localeCompare(b.id));
  dated.forEach((node, i) => position.set(node.id, { x: i * step, y: 0 }));
  unknown.forEach((node, i) => position.set(node.id, { x: i * step, y: 190 }));
  const neighbors = new Map<string, number[]>();
  for (const { source, target } of edges) {
    const event = position.get(source);
    if (!event) continue;
    const xs = neighbors.get(target) ?? [];
    xs.push(event.x);
    neighbors.set(target, xs);
  }
  const entities = nodes.filter(node => node.kind !== 'Event').map(node => {
    const xs = neighbors.get(node.id);
    return { id: node.id, x: xs ? xs.reduce((sum, x) => sum + x, 0) / xs.length : 0 };
  });
  // Entities linked to the same run of events often share a barycenter.
  // Spread those entities around that center before assigning lanes.
  const byCenter = new Map<number, typeof entities>();
  for (const entity of entities) {
    const peers = byCenter.get(entity.x) ?? [];
    peers.push(entity);
    byCenter.set(entity.x, peers);
  }
  for (const [center, peers] of byCenter) {
    peers.sort((a, b) => a.id.localeCompare(b.id));
    peers.forEach((entity, i) => { entity.x = center + (i - (peers.length - 1) / 2) * step; });
  }
  entities.sort((a, b) => a.x - b.x || a.id.localeCompare(b.id));
  const lanes = [-Infinity, -Infinity, -Infinity];
  for (const entity of entities) {
    const lane = lanes.reduce((best, last, i) =>
      Math.max(entity.x, last + step) < Math.max(entity.x, lanes[best]! + step) ? i : best, 0);
    const x = Math.max(entity.x, lanes[lane]! + step);
    lanes[lane] = x;
    position.set(entity.id, { x, y: -95 - lane * 78 });
  }
  return position;
}

export function timelineLabel(node: GraphCanvasNode) {
  if (node.kind !== 'Event') return node.label;
  return node.label + '\n' + (validTime(node.time)
    ? new Date(node.time).toLocaleString('vi-VN', { dateStyle: 'short', timeStyle: 'medium' })
    : 'Chưa rõ thời gian');
}

export function nodeSize(node: GraphCanvasNode, degree: number) {
  return node.kind === 'Event' ? 16 : 27 + Math.min(17, 3 * Math.sqrt(degree));
}
