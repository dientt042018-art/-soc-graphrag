import { ImportEvidence, type EvidenceTransfer } from './ImportEvidence';
import { Alert, Button, Drawer, Empty, Tabs } from 'antd';
import { useMemo, useRef, useState } from 'react';
import type { EventNode } from '../../../shared/api/explorer.api';
import { EvidenceInspector } from '../../../shared/components/evidence/EvidenceInspector';
import { eventTypeLabel } from '../../../shared/components/evidence/EventOverview';
import { GraphCanvas } from '../../../shared/components/graph/GraphCanvas';
import { GraphLegend } from '../../../shared/components/graph/GraphLegend';
import type { GraphCanvasNode, GraphControls, GraphSelection } from '../../../shared/components/graph/graphTypes';
import { useAppTheme } from '../../../shared/hooks/useAppTheme';
import { refKey, textField, type Environment, type EvidenceRef, type WorkspaceResult } from '../types/graphragTypes';
import { EvidenceList } from './EvidenceList';

export function EvidenceWorkspace({ result, environment, picked, select, close, transfer }: {
  transfer?: (request: EvidenceTransfer) => void;
  result: WorkspaceResult; environment: Environment; picked: EvidenceRef; select: (ref: EvidenceRef) => void; close: () => void;
}) {
  const { mode } = useAppTheme();
  const [inspecting, setInspecting] = useState(false);
  const [tab, setTab] = useState('list');
  const controls = useRef<GraphControls>(null);
  const trigger = useRef<HTMLElement>(null);
  const nodes = useMemo<GraphCanvasNode[]>(() => [
    ...result.graph.events.map(({ props }) => ({ id: props.record_id, kind: 'Event' as const,
      label: eventTypeLabel(props.source_event_type), time: props.record_time_ms })),
    ...result.graph.entities.map(({ props }) => ({ id: props.entity_id, kind: props.entity_type, label: props.identity_value })),
  ], [result.graph]);
  const edges = useMemo(() => result.graph.relationships.map(edge => ({
    id: edge.props.rel_id, source: edge.record_id, target: edge.entity_id, label: edge.type,
  })), [result.graph]);
  const selection = result.evidence.find(item => picked && refKey(item.reference) === refKey(picked));
  const nodeTarget = picked?.kind === 'events' || picked?.kind === 'entities' ? picked.key :
    textField(selection?.data.record_id) ?? textField(selection?.data.matched_record_id);
  const pathEdge = picked?.kind === 'relationships' ? textField(selection?.data.edge_id) ?? picked.key : undefined;
  const highlight: GraphSelection | null = pathEdge && edges.some(edge => edge.id === pathEdge) ?
    { kind: 'edge', id: pathEdge } : nodeTarget && nodes.some(node => node.id === nodeTarget) ?
      { kind: 'node', id: nodeTarget } : null;
  const eventReference = result.evidence.find(item => picked && item.reference.stage === picked.stage &&
    item.reference.kind === 'events' && item.reference.key === nodeTarget);
  const event = eventReference ? eventReference.data as unknown as EventNode : undefined;
  const archiveGrant = event && result.experiment?.archive_grants?.[event.props.record_id];
  const pinned = (!result.experiment || archiveGrant) && event?.props.payload_sha256 && event.props.projection_fingerprint;
  const context = useMemo(() => result.context && ({
    environment_id: result.context.environment_id, target_id: result.context.graph_target_id,
    environment_name: environment.name,
    sources: environment.sources.map(row => ({ source_id: row.id, name: row.name })),
  }), [result.context, environment]);
  function chooseGraph(value: GraphSelection | null) {
    if (!value) return;
    const ref = result.evidence.find(row => value.kind === 'edge'
      ? row.reference.kind === 'relationships' && (row.reference.key === value.id || row.data.edge_id === value.id ||
        row.data.second_edge_id === value.id)
      : row.reference.key === value.id && (row.reference.kind === 'events' || row.reference.kind === 'entities'))?.reference;
    if (ref) {
      select(ref);
    }
  }

  return <Drawer rootClassName="rag-workspace" title="Bằng chứng" open onClose={close} size="min(100vw, 700px)"
    keyboard={!inspecting}>
      {result.evidence_limited && <Alert type="warning" title="Danh sách hiển thị đã chạm giới hạn." />}
      {picked && <div className="rag-actions">
        {transfer && <ImportEvidence picked={picked} result={result} transfer={transfer} /> }
        {highlight && tab !== 'graph' && <Button size="small" onClick={() => setTab('graph')}>Xem trên đồ thị</Button>}
        {event && pinned && context && <Button size="small" onClick={click => {
          trigger.current = click.currentTarget;
          setInspecting(true);
        }}>Xem chi tiết sự kiện</Button>}
        {!selection && <span className="rag-muted">Bằng chứng này không có trong kết quả hiển thị.</span>}
      </div>}
      <Tabs activeKey={tab} onChange={setTab} items={[
        { key: 'graph', label: 'Đồ thị', children: !nodes.length ?
          <Empty description="Lượt này không có node hoặc cạnh trong tập bằng chứng." /> : <>
            <div className="rag-actions">
              <Button size="small" onClick={() => controls.current?.zoom(1.25)}>Phóng to</Button>
              <Button size="small" onClick={() => controls.current?.zoom(0.8)}>Thu nhỏ</Button>
              <Button size="small" onClick={() => controls.current?.fit()}>Fit graph</Button>
              <span className="rag-muted">{nodes.length} node · {edges.length} cạnh đã truy xuất</span>
            </div>
            <div className="rag-stage">{tab === 'graph' && <GraphCanvas nodes={nodes} edges={edges}
              selected={highlight} onSelect={chooseGraph} mode={mode} controls={controls} layout="entity" labels revision={0} />}</div>
            <GraphLegend />
          </> },
        { key: 'list', label: 'Danh sách', children: <EvidenceList result={result} selected={picked}
          select={select} environment={environment} /> },
      ]} />
    {inspecting && event && pinned && context && <EvidenceInspector event={event} context={context} requirePin archiveGrant={archiveGrant} onClose={() => {
      setInspecting(false);
      requestAnimationFrame(() => { trigger.current?.focus(); });
    }} />}
  </Drawer>;
}
