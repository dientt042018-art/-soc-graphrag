import type { EntityNode, EventNode, EvidenceBundle, GraphRelationship } from '../../shared/api/explorer.api';

export const NODE_LIMIT = 1000;
export const RELATIONSHIP_LIMIT = 3000;

export type GraphNode = { kind: 'event'; row: EventNode } | { kind: 'entity'; row: EntityNode };
export type Overlay = EvidenceBundle['data']['correlations'][number] & {
  fields: string[]; coverage: string; complete: boolean;
};
export function overlayId(pair: EvidenceBundle['data']['correlations'][number]) {
  return ['correlation', pair.rule, pair.seed_record_id, pair.matched_record_id].join(':');
}
export type GraphState = { overlays: ReadonlyMap<string, Overlay>; nodes: ReadonlyMap<string, GraphNode>; edges: ReadonlyMap<string, GraphRelationship> };

export function emptyGraph(): GraphState {
  return { overlays: new Map(), nodes: new Map(), edges: new Map() };
}

export function addEvidence(
  graph: GraphState, data: Pick<EvidenceBundle['data'], 'events' | 'entities' | 'relationships'>, additions: Overlay[] = [],
): GraphState {
  // Construct the next visible graph atomically. IDs, not labels, determine identity.
  const nodes = new Map(graph.nodes);
  const edges = new Map(graph.edges);
  for (const row of data.events) {
    const previous = nodes.get(row.props.record_id);
    if (previous && (previous.kind !== 'event' ||
      previous.row.props.projection_fingerprint !== row.props.projection_fingerprint)) {
      throw new Error('Phiên bản Event đã thay đổi. Hãy kiểm tra lại bằng chứng.');
    }
    nodes.set(row.props.record_id, { kind: 'event', row });
  }
  for (const row of data.entities) {
    const previous = nodes.get(row.props.entity_id);
    if (previous && (previous.kind !== 'entity' || previous.row.props.identity_scope !== row.props.identity_scope ||
      previous.row.props.identity_value !== row.props.identity_value || previous.row.props.entity_type !== row.props.entity_type)) {
      throw new Error('Định danh Entity không khớp.');
    }
    nodes.set(row.props.entity_id, { kind: 'entity', row });
  }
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
  const overlays = new Map(graph.overlays);
  for (const pair of additions) {
    if (pair.physical_edge !== false || !pair.rule_version || !pair.reason || !pair.outcome ||
        pair.seed_record_id === pair.matched_record_id || nodes.get(pair.seed_record_id)?.kind !== 'event' ||
        nodes.get(pair.matched_record_id)?.kind !== 'event') throw new Error('Tương quan không hợp lệ.');
    const id = overlayId(pair);
    const prior = overlays.get(id);
    if (prior && prior.rule_version !== pair.rule_version) throw new Error('Phiên bản quy tắc tương quan đã thay đổi.');
    overlays.set(id, pair);
  }
  if (nodes.size > NODE_LIMIT || edges.size + overlays.size > RELATIONSHIP_LIMIT) {
    throw new Error('Vượt giới hạn 1.000 node hoặc 3.000 cạnh. Hãy thu hẹp phạm vi hoặc xóa node.');
  }
  return { nodes, edges, overlays };
}

export function removeNode(graph: GraphState, id: string): GraphState {
  const nodes = new Map(graph.nodes);
  nodes.delete(id);
  return { nodes, overlays: new Map([...graph.overlays].filter(([, pair]) =>
    pair.seed_record_id !== id && pair.matched_record_id !== id)), edges: new Map([...graph.edges].filter(([, edge]) => edge.record_id !== id && edge.entity_id !== id)) };
}
