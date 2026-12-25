import { Alert, Button, Input, Select, Space, Spin } from 'antd';
import { Maximize, Minus, Plus, RotateCcw, X } from 'lucide-react';
import { useEffect, useMemo, useRef, useState } from 'react';
import { requestJson } from '../../../shared/api/client';
import type { EntityType, ExplorerContext } from '../../../shared/api/explorer.api';
import { eventTypeLabel } from '../../../shared/components/evidence/EventOverview';
import { producers } from '../../../shared/components/graph/graphStyles';
import { GraphCanvas } from '../../../shared/components/graph/GraphCanvas';
import type { GraphControls, GraphSelection } from '../../../shared/components/graph/graphTypes';
import { OverviewGroupPanel } from './OverviewGroupPanel';

type Group = { kind: string; count: number };

type Overview = {
  context: Pick<ExplorerContext, 'environment_id' | 'target_id'>;
  events: Group[];
  entities: (Group & { kind: EntityType })[];
  relationships: (Group & { source: string; target: string })[];
};

export function AggregatedOverview({ context, mode }: {
  context: ExplorerContext; mode: 'dark' | 'light';
}) {
  const [data, setData] = useState<Overview>();
  const [failed, setFailed] = useState(false);
  const [request, retry] = useState(0);
  const [revision, resetLayout] = useState(0);
  const [selected, select] = useState<GraphSelection | null>(null);
  const [search, setSearch] = useState('');
  const [filter, setFilter] = useState<string>();
  const [labels, setLabels] = useState(false);
  const [motion, setMotion] = useState(() => !window.matchMedia('(prefers-reduced-motion: reduce)').matches);
  const controls = useRef<GraphControls>(null);
  useEffect(() => {
    if (selected?.kind !== 'edge') return;
    const escape = (event: KeyboardEvent) => {
      if (event.key === 'Escape' && !event.defaultPrevented) select(null);
    };
    window.addEventListener('keydown', escape);
    return () => window.removeEventListener('keydown', escape);
  }, [selected]);
  useEffect(() => {
    const controller = new AbortController();
    void requestJson<Overview>('/api/explorer/overview', {
      signal: controller.signal, sameOrigin: true, cache: 'no-store',
    }).then(result => {
      if (result.context.environment_id !== context.environment_id || result.context.target_id !== context.target_id) {
        throw new Error('Overview context changed');
      }
      if (!controller.signal.aborted) setData(result);
    }).catch(() => { if (!controller.signal.aborted) setFailed(true); });
    return () => controller.abort();
  }, [context, request]);

  const { nodes, edges } = useMemo(() => {
    const groups = [
      ...(data?.events ?? []).map(row => ({
        ...row, id: 'event:' + row.kind, name: eventTypeLabel(row.kind), kind: 'Event' as const, type: row.kind,
      })),
      ...(data?.entities ?? []).map(row => ({
        ...row, id: 'entity:' + row.kind, name: row.kind === 'IPAddress' ? 'IP Address' : row.kind, type: row.kind,
      })),
    ].map(row => {
      const producer = row.kind === 'Event' ? producers[row.type] : undefined;
      return { ...row, producer: producer?.[0], label: producer?.[2] ?? row.name,
        accent: producer?.[1] ?? (row.kind === 'Event' ? '#94A3B8' : '#10B981'),
        countLabel: row.count.toLocaleString() };
    });
    const edges = (data?.relationships ?? []).map((row, index) => ({
      ...row, id: 'edge:' + index, source: 'event:' + row.source, target: 'entity:' + row.target,
      label: row.kind + ' · ' + row.count.toLocaleString(),
    })).filter(row => !filter || row.source === filter || row.target === filter);
    const connected = new Set(edges.flatMap(row => [row.source, row.target]));
    const nodes = filter ? groups.filter(row => row.id === filter || connected.has(row.id)) : groups;
    return { nodes, edges };
  }, [data, filter]);
  const node = nodes.find(row => row.id === selected?.id);
  const edge = edges.find(row => row.id === selected?.id);
  const name = (id: string) => nodes.find(row => row.id === id)?.name;
  const count = (rows?: Group[]) => rows?.reduce((sum, row) => sum + row.count, 0).toLocaleString() ?? '—';
  const matches = search.trim() ? nodes.filter(row => row.name.toLowerCase().includes(search.trim().toLowerCase())) : [];
  const legend = new Map(nodes.map(row => [row.producer ?? (row.kind === 'Event' ? 'Other Events' : 'Entity'), row.accent]));

  return <>
    <div className="kg-overview-stats">
      {Object.entries({ Events: count(data?.events), Entities: count(data?.entities),
        Relationships: count(data?.relationships) }).map(([key, value]) =>
        <div key={key}><small>{key}</small><strong>{value}</strong></div>)}
    </div>
    <div className="kg-overview-board">
      <div className="kg-overview-tools">
        <Input size="small" aria-label="Search group" placeholder="Search group…" value={search}
          onChange={event => setSearch(event.target.value)} />
        <Select size="small" aria-label="Filter groups" placeholder="Filter" allowClear value={filter}
          options={[
            ...(data?.events ?? []).map(row => ({ value: 'event:' + row.kind, label: eventTypeLabel(row.kind) })),
            ...(data?.entities ?? []).map(row => ({ value: 'entity:' + row.kind, label: row.kind })),
          ]}
          onChange={value => { setFilter(value); select(null); resetLayout(n => n + 1); }} />
        <Button size="small" aria-pressed={labels} type={labels ? 'primary' : 'default'} onClick={() => setLabels(!labels)}>Labels</Button>
        <Button size="small" aria-pressed={motion} type={motion ? 'primary' : 'default'} onClick={() => setMotion(!motion)}>Motion</Button>
      </div>
      {search.trim() && <div className="kg-overview-matches">{matches.length ? matches.map(row =>
        <Button size="small" key={row.id} onClick={() => {
          select({ kind: 'node', id: row.id }); controls.current?.focus(row.id); setSearch('');
        }}>{row.name}</Button>) : 'Không tìm thấy nhóm.'}</div>}
      <div className="kg-overview-main">
        <div className="kg-overview-canvas-column">
          <div className="kg-stage">
            <GraphCanvas grouped motion={motion} nodes={nodes} edges={edges} selected={selected} onSelect={select}
              controls={controls} mode={mode} layout="entity" labels={labels} revision={revision} />
            {failed ? <div className="kg-empty"><Alert type="error" title="Overview chưa khả dụng"
              action={<Button size="small" onClick={() => { setFailed(false); retry(n => n + 1); }}>Thử lại</Button>} /></div>
              : !data ? <div className="kg-empty"><Spin aria-label="Đang tải đồ thị" /></div>
              : !nodes.length && <div className="kg-empty">Không có nhóm trong phạm vi hiển thị.</div>}
            <Space className="kg-overview-zoom" size={4}>
              <Button size="small" title="Zoom in" aria-label="Zoom in" icon={<Plus size={14} />} onClick={() => controls.current?.zoom(1.25)} />
              <Button size="small" title="Zoom out" aria-label="Zoom out" icon={<Minus size={14} />} onClick={() => controls.current?.zoom(0.8)} />
              <Button size="small" title="Fit view" aria-label="Fit view" icon={<Maximize size={14} />} onClick={() => controls.current?.fit()} />
              <Button size="small" title="Reset view" aria-label="Reset view" icon={<RotateCcw size={14} />} onClick={() => {
                select(null); setSearch(''); setFilter(undefined); setLabels(false); resetLayout(n => n + 1);
              }} />
            </Space>
          </div>
          {legend.size > 0 && <div className="kg-overview-legend" aria-label="Graph legend">
            {[...legend].map(([name, color]) => <span key={name}>
              <i aria-hidden="true" className={name === 'Entity' ? 'entity' : ''} style={{ borderColor: color }} />
              {name}
            </span>)}
            {edges.length > 0 && <span><i aria-hidden="true" className="relationship"
              style={{ color: mode === 'dark' ? '#8295b0' : '#546680' }}>→</i>Relationship</span>}
          </div>}
        </div>
        {node && <OverviewGroupPanel key={node.id} context={context} name={node.name} producer={node.producer}
          accent={node.accent} count={node.count} close={() => select(null)}
          initial={node.kind === 'Event'
            ? { operation: 'FindEvents', filters: { source_event_type: node.type }, limit: 20, offset: 0 }
            : { operation: 'FindEntities', entity_type: node.kind, limit: 20, offset: 0 }} />}
        {edge && <aside className="kg-overview-inspector kg-overview-relationship" aria-label="Group details">
          <Button size="small" type="text" aria-label="Đóng chi tiết" icon={<X size={14} />} onClick={() => select(null)} />
          <small>RELATIONSHIP GROUP</small>
          <h2>{edge.kind}</h2>
          <p>{edge.count.toLocaleString()} relationships</p>
          <p>{name(edge.source)} → {name(edge.target)}</p>
        </aside>}
      </div>
    </div>
  </>;
}
