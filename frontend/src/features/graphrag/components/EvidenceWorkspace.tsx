import { Alert, Button, Card, Empty, Tabs } from 'antd';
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
import { ExecutionDetails } from './ExecutionDetails';

export function EvidenceWorkspace({ result, environment, picked, select, tab, setTab, collapsed, setCollapsed }: {
  result: WorkspaceResult; environment: Environment; picked: EvidenceRef | null; select: (ref: EvidenceRef) => void;
  tab: string; setTab: (tab: string) => void; collapsed: boolean; setCollapsed: (value: boolean) => void;
}) {
  const { mode } = useAppTheme();
  const [inspecting, setInspecting] = useState(false);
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
  const highlight: GraphSelection | null = picked?.kind === 'relationships' && edges.some(edge => edge.id === picked.key) ?
    { kind: 'edge', id: picked.key } : nodeTarget && nodes.some(node => node.id === nodeTarget) ?
      { kind: 'node', id: nodeTarget } : null;
  const eventReference = result.evidence.find(item => picked && item.reference.stage === picked.stage &&
    item.reference.kind === 'events' && item.reference.key === nodeTarget);
  const event = eventReference ? eventReference.data as unknown as EventNode : undefined;
  const pinned = event?.props.payload_sha256 && event.props.projection_fingerprint;
  const context = useMemo(() => result.context && ({
    environment_id: result.context.environment_id, target_id: result.context.graph_target_id,
    environment_name: environment.name,
    sources: environment.sources.map(row => ({ source_id: row.id, name: row.name })),
  }), [result.context, environment]);
  function chooseGraph(value: GraphSelection | null) {
    if (!value) return;
    const ref = result.evidence.find(row => row.reference.key === value.id &&
      (value.kind === 'edge' ? row.reference.kind === 'relationships' :
        row.reference.kind === 'events' || row.reference.kind === 'entities'))?.reference;
    if (ref) {
      select(ref);
    }
  }

  return <Card className="rag-workspace" size="small" title="Evidence Workspace"
    extra={<Button type="text" size="small" aria-expanded={!collapsed} onClick={() => setCollapsed(!collapsed)}>
      {collapsed ? 'Mở rộng' : 'Thu gọn'}
    </Button>}>
    {!collapsed && <>
      {result.evidence_limited && <Alert type="warning" title="Danh sách hiển thị đã chạm giới hạn." />}
      {picked && <div className="rag-actions">
        {highlight && tab !== 'graph' && <Button size="small" onClick={() => setTab('graph')}>Xem trên đồ thị</Button>}
        {event && pinned && context && <Button size="small" onClick={click => {
          trigger.current = click.currentTarget;
          setInspecting(true);
        }}>Mở Evidence Inspector</Button>}
        {!selection && <span className="rag-muted">Evidence Unavailable</span>}
      </div>}
      <Tabs activeKey={tab} onChange={setTab} items={[
        { key: 'graph', label: 'Evidence Graph', children: !nodes.length ?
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
        { key: 'list', label: 'Evidence List', children: <EvidenceList result={result} selected={picked}
          select={select} environment={environment} /> },
        { key: 'details', label: 'Execution Details', children: <ExecutionDetails result={result} /> },
      ]} />
    </>}
    {inspecting && event && pinned && context && <EvidenceInspector event={event} context={context} requirePin onClose={() => {
      setInspecting(false);
      requestAnimationFrame(() => { trigger.current?.focus(); });
    }} />}
  </Card>;
}
