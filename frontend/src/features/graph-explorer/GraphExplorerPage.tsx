import { Alert, Button, Card, Segmented, Skeleton } from 'antd';
import { ChevronLeft, Network, X } from 'lucide-react';
import { useMemo, useRef, useState } from 'react';
import { EvidenceInspector } from '../../shared/components/evidence/EvidenceInspector';
import { GraphCanvas } from '../../shared/components/graph/GraphCanvas';
import { GraphLegend } from '../../shared/components/graph/GraphLegend';
import { GraphToolbar } from '../../shared/components/graph/GraphToolbar';
import type { EventFilters } from '../../shared/api/explorer.api';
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
  const overviewFilters = useRef<EventFilters>({});
  const [showResults, setShowResults] = useState(true);
  const [layout, setLayout] = useState<GraphLayout>('entity');
  const [labels, setLabels] = useState(true);
  const nodes = useMemo(() => [...model.graph.nodes].map(([id, node]) => ({
    id,
    label: graphLabel(node),
    kind: node.kind === 'event' ? 'Event' as const : node.row.props.entity_type,
    time: node.kind === 'event' ? node.row.props.record_time_ms : undefined,
  })), [model.graph.nodes]);
  const edges = useMemo(() => [...model.graph.edges].map(([id, edge]) => ({
    id, source: edge.record_id, target: edge.entity_id, label: edge.type,
  })), [model.graph.edges]);
  const { context, selected, search, busy, correlation, view, coverage } = model;
  const overview = view === 'overview';
  const expansion = search?.query.operation === 'ExpandEntity' && search.query.entity_id === selected?.id
    ? search.bundle : null;
  const atLimit = nodes.length === NODE_LIMIT || edges.length === RELATIONSHIP_LIMIT;
  const loadingSearch = busy === 'FindEvents' || busy === 'FindEntities' || busy === 'ExpandEntity';

  return <section className="kg-explorer" aria-labelledby="kg-title">
    <header className="kg-heading"><h1 id="kg-title">Graph Explorer</h1>
      <div className="kg-view-controls">
        <Segmented<ExplorerMode> aria-label="Chế độ trực quan" value={view} onChange={next => {
          overviewFilters.current = {};
          model.changeView(next);
          setLayout(next === 'overview' ? 'entity' : 'timeline');
          setShowResults(true);
        }} options={[{ label: 'Overview', value: 'overview' }, { label: 'Search & Explore', value: 'search' }]} />
        {context && <span className="kg-muted">{context.environment_name}</span>}
      </div>
    </header>
    {!context && (model.contextError ?
      <Alert type="error" showIcon title="Explorer chưa khả dụng"
        description="Kiểm tra Explorer API và target đã xác minh."
        action={<Button size="small" onClick={model.retryContext}>Thử lại</Button>} /> :
      <Card size="small"><Skeleton active aria-label="Đang kiểm tra Explorer" /></Card>)}
    {context && <Card size="small"><GraphSearchPanel key={view} overview={overview} context={context}
      busy={Boolean(busy)} find={query => {
      if (overview && query.operation === 'FindEvents') {
        overviewFilters.current = query.filters;
        void model.overview(query.filters);
        return;
      }
      setShowResults(true);
      void model.find(query);
    }} /></Card>}
    {model.notice && <Alert type="warning" showIcon title={model.notice} />}
    {coverage?.complete === false && <Alert type="warning" showIcon
      title="Chỉ hiển thị một phần đồ thị. Dùng bộ lọc để thu hẹp kết quả." />}
    {atLimit && <Alert type="warning" showIcon title="Đã chạm giới hạn hiển thị của đồ thị." />}
    <div className="kg-workspace">
      {!overview && showResults && context && <aside className="kg-panel kg-results" aria-label="Kết quả Explorer">
        <div className="kg-panel-header"><h2>Kết quả</h2>
          <Button type="text" size="small" aria-label="Thu gọn kết quả" icon={<ChevronLeft size={17} />}
            onClick={() => setShowResults(false)} />
        </div>
        <div className="kg-panel-body"><GraphSearchResults context={context} search={search}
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
        <GraphToolbar count={nodes.length} relationships={edges.length} clear={model.clear}
          total={coverage?.total} mode={layout} setMode={setLayout} labels={labels} toggleLabels={() => setLabels(value => !value)}
          reload={overview && context ? () => void model.overview(overviewFilters.current) : undefined}
          fit={() => controls.current?.fit()} layout={() => controls.current?.layout()} zoom={factor => controls.current?.zoom(factor)} />
        <div className="kg-stage">
          <GraphCanvas nodes={nodes} edges={edges} selected={selected} onSelect={model.setSelected}
            mode={mode} controls={controls} layout={layout} labels={labels} revision={model.revision} />
          {nodes.length === 0 && <div className="kg-empty">
            <Network size={28} aria-hidden />
            <p>{busy ? 'Đang tải đồ thị…' : overview ? 'Không có node trong phạm vi hiển thị.' : 'Tìm Event hoặc Entity để hiển thị đồ thị.'}</p>
          </div>}
        </div>
        <GraphLegend />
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
    </div>
    {model.inspector && context && <EvidenceInspector key={model.inspector.props.record_id}
      context={context} event={model.inspector} onClose={() => {
        model.setInspector(null);
        requestAnimationFrame(() => {
          if (inspectorTrigger.current?.isConnected) inspectorTrigger.current.focus();
        });
      }} />}
  </section>;
}
