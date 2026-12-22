import type { EntityNode, EventNode, EvidenceBundle, GraphRelationship } from '../../shared/api/explorer.api';

export const NODE_LIMIT = 1000;
export const RELATIONSHIP_LIMIT = 3000;

export type GraphNode = { kind: 'event'; row: EventNode } | { kind: 'entity'; row: EntityNode };
export type GraphState = { nodes: ReadonlyMap<string, GraphNode>; edges: ReadonlyMap<string, GraphRelationship> };

export function emptyGraph(): GraphState {
  return { nodes: new Map(), edges: new Map() };
}

export function addEvidence(
  graph: GraphState, data: Pick<EvidenceBundle['data'], 'events' | 'entities' | 'relationships'>,
): GraphState {
  // Construct the next visible graph atomically. IDs, not labels, determine identity.
  const nodes = new Map(graph.nodes);
  const edges = new Map(graph.edges);
  for (const row of data.events) nodes.set(row.props.record_id, { kind: 'event', row });
  for (const row of data.entities) nodes.set(row.props.entity_id, { kind: 'entity', row });
  for (const edge of data.relationships) {
    if (nodes.get(edge.record_id)?.kind !== 'event' || nodes.get(edge.entity_id)?.kind !== 'entity') {
      throw new Error('Cạnh thiếu endpoint hợp lệ. Đồ thị giữ nguyên.');
    }
    const existing = edges.get(edge.props.rel_id);
    if (existing && (existing.record_id !== edge.record_id ||
        existing.entity_id !== edge.entity_id || existing.type !== edge.type)) {
      throw new Error('Relationship ID trả về không khớp cạnh đã hiển thị.');
    }
    edges.set(edge.props.rel_id, edge);
  }
  if (nodes.size > NODE_LIMIT || edges.size > RELATIONSHIP_LIMIT) {
    throw new Error('Vượt giới hạn 1.000 node hoặc 3.000 cạnh. Hãy thu hẹp phạm vi hoặc xóa node.');
  }
  return { nodes, edges };
}

export function removeNode(graph: GraphState, id: string): GraphState {
  const nodes = new Map(graph.nodes);
  nodes.delete(id);
  return { nodes, edges: new Map([...graph.edges].filter(([, edge]) => edge.record_id !== id && edge.entity_id !== id)) };
}
