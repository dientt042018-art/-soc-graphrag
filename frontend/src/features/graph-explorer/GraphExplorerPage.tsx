import { useAuth } from '../auth/context';
import { InvestigationAI } from './components/InvestigationAI';
import { EvidenceImport } from './components/EvidenceImport';
import type { EvidenceTransfer } from '../graphrag/components/ImportEvidence';
import type { useGraphRAG } from '../graphrag/hooks/useGraphRAG';
import { useLocation } from 'react-router';
import type { Seed } from '../graphrag/types/graphragTypes';
import './graphAI.css';
import { InvestigationPanel } from './components/InvestigationPanel';
import { useInvestigation } from './hooks/useInvestigation';
import { Timeline } from './components/Timeline';
import { RelatedResults } from './components/RelatedResults';
import { Alert, Button, Card, Segmented, Skeleton, Space } from 'antd';
import { ChevronLeft, Maximize, Minus, Network, Plus, RotateCcw, X } from 'lucide-react';
import { useEffect, useMemo, useRef, useState } from 'react';
import { EvidenceInspector } from '../../shared/components/evidence/EvidenceInspector';
import { GraphCanvas } from '../../shared/components/graph/GraphCanvas';
import { producers } from '../../shared/components/graph/graphStyles';
import { GraphToolbar } from '../../shared/components/graph/GraphToolbar';
import { AggregatedOverview } from './components/AggregatedOverview';
import type { GraphControls, GraphLayout } from '../../shared/components/graph/graphTypes';
import { useAppTheme } from '../../shared/hooks/useAppTheme';
import { graphLabel, GraphDetailsPanel } from './components/GraphDetailsPanel';
import { GraphSearchPanel } from './components/GraphSearchPanel';
import { GraphSearchResults } from './components/GraphSearchResults';
import { NODE_LIMIT, RELATIONSHIP_LIMIT } from './graphState';
import { useGraphExplorer, type ExplorerMode } from './hooks/useGraphExplorer';
import './graphExplorer.css';

export default function GraphExplorerPage({ chat, transfer, request, dismiss, openWorkspace }: {
  chat: ReturnType<typeof useGraphRAG>; transfer: (request: EvidenceTransfer) => void;
  request?: EvidenceTransfer; dismiss: () => void; openWorkspace: () => void;
}) {
  const [ai, setAI] = useState<{ scene: number; initial: (Seed & { label: string })[] }>();
  const location = useLocation();
  const { registerDraft } = useAuth();
  const [timeline, setTimeline] = useState(false);
  const model = useGraphExplorer();
  const { mode } = useAppTheme();
  const controls = useRef<GraphControls>(null);
  const inspectorTrigger = useRef<HTMLElement>(null);
  const [showResults, setShowResults] = useState(true);
  const [layout, setLayout] = useState<GraphLayout>('entity');
  const [labels, setLabels] = useState(true);
  const [zone, setZone] = useState('UTC');
  const [range, setRange] = useState<number[]>();
  const investigation = useInvestigation({
    graph: model.graph, replace: model.replaceGraph, cancel: model.cancel, controls,
    view: { timeline, layout, labels, timezone: zone, window: range },
    restore: saved => {
      setTimeline(saved.timeline ?? false);
      setLayout(saved.layout ?? 'entity');
      setLabels(saved.labels ?? true);
      try {
        const timezone = saved.timezone ?? 'UTC';
        new Intl.DateTimeFormat('vi', { timeZone: timezone });
        setZone(timezone);
      } catch { setZone('UTC'); }
      setRange(saved.window ?? undefined);
    },
  });
  useEffect(() => {
    model.restricted.current = investigation.workspaceNodes;
  }, [model.restricted, investigation.workspaceNodes]);
  useEffect(() => {
    if (location.pathname !== '/graph' || !investigation.opened) return;
    const url = new URL(window.location.href);
    if (url.searchParams.get('investigation') === investigation.opened.id) return;
    url.searchParams.set('investigation', investigation.opened.id);
    window.history.replaceState(window.history.state, '', url);
  }, [location.pathname, investigation.opened]);
  useEffect(() => {
    if (investigation.dirty) return registerDraft({save:investigation.save,busy:investigation.busy || model.busy});
  }, [investigation, model.busy, registerDraft]);
  const nodes = useMemo(() => [...model.graph.nodes].map(([id, node]) => {
    const producer = node.kind === 'event' ? producers[node.row.props.source_event_type] : undefined;
    return {
    id,
    label: producer?.[2] ?? graphLabel(node),
    producer: producer?.[0],
    accent: producer?.[1] ?? (node.kind === 'event' ? '#94A3B8' : '#10B981'),
    kind: node.kind === 'event' ? 'Event' as const : node.row.props.entity_type,
    time: node.kind === 'event' ? node.row.props.record_time_ms : undefined,
    };
  }), [model.graph.nodes]);
  const edges = useMemo(() => [...[...model.graph.edges].map(([id, edge]) => ({
    id, source: edge.record_id, target: edge.entity_id, label: edge.type,
  })), ...[...model.graph.overlays].map(([id, pair]) => ({
    id, source: pair.seed_record_id, target: pair.matched_record_id, label: pair.rule, overlay: true,
  }))], [model.graph]);
  const { context, selected, busy, view, preview, exploration, search } = model;
  const overview = view === 'overview';
  const visible = preview === 'search' ? search : exploration;
  const atLimit = nodes.length === NODE_LIMIT || edges.length === RELATIONSHIP_LIMIT;
  const legend = new Map(nodes.map(node => [node.producer ?? (node.kind === 'Event' ? 'Other Events' : 'Entity'), node.accent]));

  return <section className="kg-explorer" aria-labelledby="kg-title">
    <header className="kg-heading"><h1 id="kg-title">Knowledge Graph</h1>
      <div className="kg-view-controls">
        <Segmented<ExplorerMode> aria-label="Chế độ trực quan" value={view} onChange={next => {
          model.changeView(next);
          setShowResults(true);
        }} options={[{ label: 'Overview', value: 'overview' }, { label: 'Explore', value: 'search' }]} />
        {context && <span className="kg-muted">{context.environment_name}</span>}
      </div>
    </header>
    <InvestigationPanel model={investigation} graphBusy={busy}
      node={selected?.kind === 'node' ? selected.id : undefined} />
    {request && <EvidenceImport key={investigation.scene + request.response + JSON.stringify(request.evidence)}
      graph={model.graph} graphId={investigation.opened?.id} title={investigation.title} request={request}
      compatible={context?.target_id === request.target && context?.environment_id === request.environment}
      busy={busy || investigation.busy} dismiss={dismiss} commit={batch => {
        model.mergeImport(batch);
        investigation.importBatch(batch);
      }} />}
    {!context && (model.contextError ?
      <Alert type="error" showIcon title="Explorer chưa khả dụng"
        description="Kiểm tra Explorer API và target đã xác minh."
        action={<Button size="small" onClick={model.retryContext}>Thử lại</Button>} /> :
      <Card size="small"><Skeleton active aria-label="Đang kiểm tra Explorer" /></Card>)}
    {overview && context && <AggregatedOverview key={context.target_id + context.environment_id}
      context={context} mode={mode} />}
    {!overview && <div inert={investigation.busy}>{context && <Card size="small"><GraphSearchPanel context={context}
      busy={Boolean(busy)} find={query => {
      setShowResults(true);
      void model.find(query);
    }} /></Card>}
    {model.notice && <Alert type="warning" showIcon title={model.notice} />}

    {context && <Button onClick={() => {
      const initial: (Seed & { label: string })[] = [];
      for (const id of model.selectedIds) {
        const node = model.graph.nodes.get(id);
        if (!node || investigation.workspaceNodes.has(id)) continue;
        const pin = node.kind === 'event' ? node.row.props.projection_fingerprint : undefined;
        if (node.kind === 'event' && typeof pin !== 'string') continue;
        initial.push({kind:node.kind,id,projection_fingerprint: typeof pin === 'string' ? pin : undefined,
          label:graphLabel(node) + (node.kind === 'entity' ? ' · ' +
            (context.scopes.find(s => s.token === node.row.props.identity_scope)?.label ?? node.row.props.identity_scope) :
            ' · ' + (context.sources.find(s => s.source_id === node.row.props.source_id)?.name ?? 'Event'))});
      }
      if (initial.length !== model.selectedIds.size) return;
      setAI({scene:investigation.scene,initial});
    }} disabled={[...model.selectedIds].some(id => investigation.workspaceNodes.has(id))}>Ask AI</Button>}
    {atLimit && <Alert type="warning" showIcon title="Đã chạm giới hạn hiển thị của đồ thị." />}
    <Segmented value={timeline ? 'Timeline View' : 'Graph View'} options={['Graph View', 'Timeline View']}
      onChange={value => { setTimeline(value === 'Timeline View'); investigation.changed(); }} />
    {timeline && context && <Timeline key={investigation.scene} model={model} zone={zone} range={range}
      setZone={value => { setZone(value); investigation.changed(); }}
      setRange={value => { setRange(value); investigation.changed(); }}
      inspect={(event, trigger) => { inspectorTrigger.current = trigger; if (!investigation.workspaceNodes.has(event.props.record_id)) model.setInspector(event); }}
      focus={id => {
        model.setSelected({ kind: 'node', id });
        setTimeline(false);
        investigation.changed();
        requestAnimationFrame(() => controls.current?.focus(id));
      }} />}
    <div className="kg-workspace kg-explore-workspace" style={timeline ? { visibility: 'hidden', height: 0, overflow: 'hidden' } : undefined}>
      {!overview && showResults && context && <aside className="kg-panel kg-results" aria-label="Kết quả Explorer">
        <div className="kg-panel-header"><Segmented value={preview} size="small"
          options={[{ label: 'Tìm kiếm', value: 'search' }, { label: 'Khám phá', value: 'explore' }]}
          onChange={model.setPreview} />
          <Button type="text" size="small" aria-label="Thu gọn kết quả" icon={<ChevronLeft size={17} />}
            onClick={() => setShowResults(false)} />
        </div>
        <div className="kg-panel-body">{busy ? <><p role="status">Đang xác minh bằng chứng…</p><Button onClick={model.cancel}>Hủy yêu cầu</Button></> :
          preview === 'explore' && model.groups ? <RelatedResults groups={model.groups} witness={model.witness}
            context={context} graph={model.graph} related={model.related} add={model.addWitness} back={model.back} /> :
          visible ? <GraphSearchResults key={preview} preview={visible} context={context} graph={model.graph}
            disabled={busy} find={model.find} add={model.add} /> :
            <p className="kg-muted">{preview === 'search' ? 'Tìm và chọn các node cần thêm.' : 'Chọn node trên đồ thị để khám phá.'}</p>}</div>
      </aside>}
      <div className="kg-board" aria-busy={Boolean(busy)}>
        {!overview && !showResults && context && <Button className="kg-reopen" size="small" onClick={() => setShowResults(true)}>Hiện kết quả</Button>}
        <GraphToolbar viewportControls={false} count={nodes.length} relationships={model.graph.edges.size} clear={model.clear}
          mode={layout} setMode={value => { setLayout(value); investigation.changed(); }}
          labels={labels} toggleLabels={() => { setLabels(value => !value); investigation.changed(); }}
          fit={() => controls.current?.fit()} layout={() => controls.current?.layout()} zoom={factor => controls.current?.zoom(factor)} />
        <div className="kg-selection">
          <span>{model.graph.overlays.size} tương quan</span>
          <span>{model.selectedIds.size ? `Đã chọn ${model.selectedIds.size} node` : 'Ctrl / Shift + nhấp để chọn nhiều node'}</span>
          {!!model.selectedIds.size && <Button size="small" danger onClick={model.remove}>Xóa khỏi đồ thị</Button>}
        </div>
        <div className="kg-stage">
          <GraphCanvas initialViewport={investigation.initialViewport} onViewChange={investigation.changed} selectedIds={model.selectedIds} exploreStyle nodes={nodes} edges={edges} selected={selected} onSelect={model.setSelected}
            mode={mode} controls={controls} layout={layout} labels={labels} revision={0} />
          {nodes.length === 0 && <div className="kg-empty">
            <Network size={28} aria-hidden />
            <p>{busy ? 'Đang tải đồ thị…' : overview ? 'Không có node trong phạm vi hiển thị.' : 'Chọn kết quả và nhấn Thêm vào đồ thị.'}</p>
          </div>}
          {legend.size > 0 && <div className="kg-overview-legend" aria-label="Graph legend">
            {[...legend].map(([name, color]) => <span key={name}>
              <i aria-hidden="true" className={name === 'Entity' ? 'entity' : ''} style={{ borderColor: color }} />{name}
            </span>)}
            {model.graph.overlays.size > 0 && <span>┄▷ Tương quan</span>}
            {model.graph.edges.size > 0 && <span><i aria-hidden="true" className="relationship"
              style={{ color: mode === 'dark' ? '#8295b0' : '#546680' }}>→</i>Relationship</span>}
          </div>}
          <Space className="kg-overview-zoom" size={4}>
            <Button size="small" title="Zoom in" aria-label="Zoom in" icon={<Plus size={14} />} disabled={!nodes.length} onClick={() => controls.current?.zoom(1.25)} />
            <Button size="small" title="Zoom out" aria-label="Zoom out" icon={<Minus size={14} />} disabled={!nodes.length} onClick={() => controls.current?.zoom(0.8)} />
            <Button size="small" title="Fit view" aria-label="Fit view" icon={<Maximize size={14} />} disabled={!nodes.length} onClick={() => controls.current?.fit()} />
            <Button size="small" title="Reset view" aria-label="Reset view" icon={<RotateCcw size={14} />} disabled={!nodes.length} onClick={() => controls.current?.layout()} />
          </Space>
        </div>
        {layout === 'timeline' && nodes.length > 0 && <p className="kg-timeline-note">
          Trái đến phải theo thứ tự thời gian địa phương. Khoảng cách giữa các Event là đồng đều.
          Kéo ngang để xem tiếp. Event chưa rõ thời gian nằm ở hàng riêng.
        </p>}
      </div>
      {context && ai?.scene === investigation.scene ? <aside className="kg-panel kg-details kg-ai" aria-label="AI điều tra">
        <InvestigationAI key={investigation.scene} initial={ai.initial} scene={ai.scene} chat={chat}
          context={context} range={range} transfer={transfer} openWorkspace={openWorkspace} enabled={!investigation.busy}
          close={() => setAI(undefined)} />
      </aside> : selected && context && <aside className="kg-panel kg-details" aria-label="Chi tiết đồ thị">
        <div className="kg-panel-header"><h2>Chi tiết</h2>
          <Button type="text" size="small" aria-label="Đóng chi tiết" icon={<X size={16} />}
            onClick={() => model.setSelected(null)} />
        </div>
        {selected.kind === 'node' && investigation.workspaceNodes.has(selected.id) ?
          <Alert type="info" title="Bằng chứng Workspace" description="Mở lượt trả lời gốc để kiểm tra chi tiết và archive." /> :
        <div className="kg-panel-body"><GraphDetailsPanel key={selected.id} graph={model.graph} context={context} selected={selected}
          reset={model.resetRelated} related={query => { setShowResults(true); void model.related(query); }}
          busy={busy} select={model.setSelected} find={query => { setShowResults(true); void model.find(query); }}
          inspect={(event, trigger) => {
            inspectorTrigger.current = trigger;
            model.setInspector(event);
          }} /></div>}
      </aside>}
    </div></div>}
    {model.inspector && context && <EvidenceInspector key={model.inspector.props.record_id}
      context={context} event={model.inspector} onClose={() => {
        model.setInspector(null);
        requestAnimationFrame(() => {
          if (inspectorTrigger.current?.isConnected) inspectorTrigger.current.focus();
        });
      }} />}
  </section>;
}
