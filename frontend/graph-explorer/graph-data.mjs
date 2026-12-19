export const NODE_LIMIT = 100;
export const RELATIONSHIP_LIMIT = 200;

export function graphElements(data, currentNodes, currentEdges) {
  const nodes = new Map();
  const edges = new Map();
  for (const { props } of data.events) {
    nodes.set(props.record_id, { id: props.record_id, kind: "event", label: props.source_event_type });
  }
  for (const { props } of data.entities) {
    nodes.set(props.entity_id, {
      id: props.entity_id,
      kind: "entity",
      label: `${props.entity_type} · ${props.identity_value}`,
      entityType: props.entity_type,
    });
  }
  for (const edge of data.relationships) {
    const { record_id: source, entity_id: target, type: label } = edge;
    if ((!nodes.has(source) && !currentNodes.has(source)) ||
        (!nodes.has(target) && !currentNodes.has(target))) {
      throw new Error("Relationship endpoint is missing from the evidence.");
    }
    edges.set(edge.props.rel_id, { id: edge.props.rel_id, source, target, label });
  }
  if (new Set([...currentNodes, ...nodes.keys()]).size > NODE_LIMIT ||
      new Set([...currentEdges, ...edges.keys()]).size > RELATIONSHIP_LIMIT) {
    throw new Error("This selection exceeds 100 nodes or 200 relationships. Clear the graph or select a smaller scope.");
  }
  return [
    ...[...nodes.values()].filter(node => !currentNodes.has(node.id)).map(data => ({ group: "nodes", data })),
    ...[...edges.values()].filter(edge => !currentEdges.has(edge.id)).map(data => ({ group: "edges", data })),
  ];
}
