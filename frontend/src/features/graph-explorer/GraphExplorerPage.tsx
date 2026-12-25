import { Alert, Button, Card, Segmented, Skeleton, Space } from 'antd';
import { ChevronLeft, Maximize, Minus, Network, Plus, RotateCcw, X } from 'lucide-react';
import { useMemo, useRef, useState } from 'react';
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

export default function GraphExplorerPage() {
  const model = useGraphExplorer();
  const { mode } = useAppTheme();
  const controls = useRef<GraphControls>(null);
  const inspectorTrigger = useRef<HTMLElement>(null);
  const [showResults, setShowResults] = useState(true);
  const [layout, setLayout] = useState<GraphLayout>('entity');
  const [labels, setLabels] = useState(true);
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
  const edges = useMemo(() => [...model.graph.edges].map(([id, edge]) => ({
    id, source: edge.record_id, target: edge.entity_id, label: edge.type,
  })), [model.graph.edges]);
  const { context, selected, search, busy, correlation, view, coverage } = model;
  const overview = view === 'overview';
  const expansion = search?.query.operation === 'ExpandEntity' && search.query.entity_id === selected?.id
    ? search.bundle : null;
  const atLimit = nodes.length === NODE_LIMIT || edges.length === RELATIONSHIP_LIMIT;
  const loadingSearch = busy === 'FindEvents' || busy === 'FindEntities' || busy === 'ExpandEntity';
  const legend = new Map(nodes.map(node => [node.producer ?? (node.kind === 'Event' ? 'Other Events' : 'Entity'), node.accent]));

  return <section className="kg-explorer" aria-labelledby="kg-title">
    <header className="kg-heading"><h1 id="kg-title">Knowledge Graph</h1>
      <div className="kg-view-controls">
        <Segmented<ExplorerMode> aria-label="Chế độ trực quan" value={view} onChange={next => {
          model.changeView(next);
          setLayout(next === 'overview' ? 'entity' : 'timeline');
          setShowResults(true);
        }} options={[{ label: 'Overview', value: 'overview' }, { label: 'Explore', value: 'search' }]} />
        {context && <span className="kg-muted">{context.environment_name}</span>}
      </div>
    </header>
    {!context && (model.contextError ?
      <Alert type="error" showIcon title="Explorer chưa khả dụng"
        description="Kiểm tra Explorer API và target đã xác minh."
        action={<Button size="small" onClick={model.retryContext}>Thử lại</Button>} /> :
      <Card size="small"><Skeleton active aria-label="Đang kiểm tra Explorer" /></Card>)}
    {overview && context && <AggregatedOverview key={context.target_id + context.environment_id}
      context={context} mode={mode} />}
    {!overview && <>{context && <Card size="small"><GraphSearchPanel context={context}
      busy={Boolean(busy)} find={query => {
      setShowResults(true);
      void model.find(query);
    }} /></Card>}
    {model.notice && <Alert type="warning" showIcon title={model.notice} />}
    {coverage?.complete === false && <Alert type="warning" showIcon
      title="Chỉ hiển thị một phần đồ thị. Dùng bộ lọc để thu hẹp kết quả." />}
    {atLimit && <Alert type="warning" showIcon title="Đã chạm giới hạn hiển thị của đồ thị." />}
    <div className="kg-workspace kg-explore-workspace">
      {!overview && showResults && context && <aside className="kg-panel kg-results" aria-label="Kết quả Explorer">
        <div className="kg-panel-header"><h2>Kết quả</h2>
          <Button type="text" size="small" aria-label="Thu gọn kết quả" icon={<ChevronLeft size={17} />}
            onClick={() => setShowResults(false)} />
        </div>
        <div className="kg-panel-body"><GraphSearchResults context={context} search={search} selectedId={selected?.id}
          loading={loadingSearch} disabled={Boolean(busy)} find={query => void model.find(query)}
          addEvent={event => {
            controls.current?.focus(event.props.record_id);
            void model.addEvent(event);
          }} addEntity={entity => {
            controls.current?.focus(entity.props.entity_id);
            model.addEntity(entity);
          }} /></div>
      </aside>}
      <div className="kg-board" aria-busy={Boolean(busy)}>
        {!overview && !showResults && context && <Button className="kg-reopen" size="small" onClick={() => setShowResults(true)}>Hiện kết quả</Button>}
        <GraphToolbar viewportControls={false} count={nodes.length} relationships={edges.length} clear={model.clear}
          total={coverage?.total} mode={layout} setMode={setLayout} labels={labels} toggleLabels={() => setLabels(value => !value)}
          fit={() => controls.current?.fit()} layout={() => controls.current?.layout()} zoom={factor => controls.current?.zoom(factor)} />
        <div className="kg-stage">
          <GraphCanvas exploreStyle nodes={nodes} edges={edges} selected={selected} onSelect={model.setSelected}
            mode={mode} controls={controls} layout={layout} labels={labels} revision={model.revision} />
          {nodes.length === 0 && <div className="kg-empty">
            <Network size={28} aria-hidden />
            <p>{busy ? 'Đang tải đồ thị…' : overview ? 'Không có node trong phạm vi hiển thị.' : 'Tìm Event hoặc Entity để hiển thị đồ thị.'}</p>
          </div>}
          {legend.size > 0 && <div className="kg-overview-legend" aria-label="Graph legend">
            {[...legend].map(([name, color]) => <span key={name}>
              <i aria-hidden="true" className={name === 'Entity' ? 'entity' : ''} style={{ borderColor: color }} />{name}
            </span>)}
            {edges.length > 0 && <span><i aria-hidden="true" className="relationship"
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
      {selected && context && <aside className="kg-panel kg-details" aria-label="Chi tiết đồ thị">
        <div className="kg-panel-header"><h2>Chi tiết</h2>
          <Button type="text" size="small" aria-label="Đóng chi tiết" icon={<X size={16} />}
            onClick={() => model.setSelected(null)} />
        </div>
        <div className="kg-panel-body"><GraphDetailsPanel graph={model.graph} context={context} selected={selected}
          busy={Boolean(busy)} result={correlation?.recordId === selected.id ? correlation.bundle : null}
          expansion={expansion} select={model.setSelected} remove={model.remove}
          expand={entity => { setShowResults(true); void model.expand(entity); }}
          loadEvent={event => void model.addEvent(event)} correlate={(event, rule) => void model.correlate(event, rule)}
          inspect={(event, trigger) => {
            inspectorTrigger.current = trigger;
            model.setInspector(event);
          }} /></div>
      </aside>}
    </div></>}
    {model.inspector && context && <EvidenceInspector key={model.inspector.props.record_id}
      context={context} event={model.inspector} onClose={() => {
        model.setInspector(null);
        requestAnimationFrame(() => {
          if (inspectorTrigger.current?.isConnected) inspectorTrigger.current.focus();
        });
      }} />}
  </section>;
}
