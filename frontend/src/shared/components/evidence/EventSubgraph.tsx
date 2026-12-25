import { Alert, Button, Space } from 'antd';
import { Maximize, Minus, Plus } from 'lucide-react';
import { useMemo, useRef, useState } from 'react';
import type { EvidenceBundle } from '../../api/explorer.api';
import { GraphCanvas } from '../graph/GraphCanvas';
import { producers } from '../graph/graphStyles';
import type { GraphControls, GraphSelection } from '../graph/graphTypes';
import { eventTypeLabel } from './EventOverview';

export function EventSubgraph({ bundle, recordId }: { bundle: EvidenceBundle; recordId: string }) {
  const controls = useRef<GraphControls>(null);
  const [selected, select] = useState<GraphSelection | null>(null);
  const graph = useMemo(() => {
    const { events, entities, relationships } = bundle.data;
    const event = events[0];
    const ids = new Set(entities.map(row => row.props.entity_id));
    const links = new Set(relationships.map(row => row.entity_id));
    if (!bundle.metadata.complete || events.length !== 1 || event?.props.record_id !== recordId ||
        ids.size !== entities.length || ids.size !== links.size ||
        relationships.some(row => row.record_id !== recordId || !ids.has(row.entity_id)) ||
        new Set(relationships.map(row => row.props.rel_id)).size !== relationships.length) return null;
    const producer = producers[event.props.source_event_type];
    const accent = producer?.[1] ?? '#94A3B8';
    return {
      accent, producer: producer?.[0],
      nodes: [
        { id: recordId, kind: 'Event' as const, label: producer?.[2] ?? eventTypeLabel(event.props.source_event_type), accent },
        ...entities.map(({ props }) => ({ id: props.entity_id, kind: props.entity_type, label: props.identity_value, accent: '#10B981' })),
      ],
      edges: relationships.map(row => ({
        id: row.props.rel_id, source: row.record_id, target: row.entity_id, label: row.type,
      })),
    };
  }, [bundle, recordId]);
  if (!graph) return <Alert type="warning" showIcon title="Không thể hiển thị đồ thị con đầy đủ." />;
  return <>
    {graph.edges.length === 0 && <p>Sự kiện này không có thực thể liên kết trực tiếp.</p>}
    <div className="evidence-event-graph">
      <GraphCanvas eventPreview exploreStyle nodes={graph.nodes} edges={graph.edges}
        selected={selected} onSelect={select} mode="dark" controls={controls} layout="entity" labels revision={0} />
      <Space className="evidence-event-graph-controls">
        <Button size="small" title="Phóng to" aria-label="Phóng to" icon={<Plus size={14} />} onClick={() => controls.current?.zoom(1.25)} />
        <Button size="small" title="Thu nhỏ" aria-label="Thu nhỏ" icon={<Minus size={14} />} onClick={() => controls.current?.zoom(0.8)} />
        <Button size="small" title="Fit View" aria-label="Fit View" icon={<Maximize size={14} />} onClick={() => controls.current?.fit()} />
      </Space>
    </div>
    <div className="evidence-event-graph-legend" aria-label="Chú giải đồ thị">
      <span><i style={{ borderColor: graph.accent }} />Event{graph.producer ? ` · ${graph.producer}` : ''}</span>
      {graph.edges.length > 0 && <><span><i className="entity" />Entity</span><span>→ Relationship</span></>}
      <span>{graph.nodes.length - 1} Entity · {graph.edges.length} Relationship</span>
    </div>
  </>;
}
