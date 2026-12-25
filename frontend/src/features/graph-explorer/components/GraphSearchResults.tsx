import { Alert, Button, Empty, Skeleton } from 'antd';
import type { EntityNode, EventNode, EvidenceBundle, ExplorerContext } from '../../../shared/api/explorer.api';
import { eventTime, eventTypeLabel } from '../../../shared/components/evidence/EventOverview';
import type { SearchOperation } from '../hooks/useGraphExplorer';
import { producers } from '../../../shared/components/graph/graphStyles';

export function GraphSearchResults({ search, loading, disabled, context, find, addEvent, addEntity, selectedId }: {
  search: { query: SearchOperation; bundle: EvidenceBundle } | null;
  loading: boolean; disabled: boolean; context: ExplorerContext; find: (query: SearchOperation) => void;
  addEvent: (event: EventNode) => void; addEntity: (entity: EntityNode) => void;
  selectedId?: string;
}) {
  if (loading) return <Skeleton active aria-label="Đang tải kết quả" />;
  if (!search) return <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="Chọn bộ lọc và tìm kiếm." />;
  const { query, bundle } = search;
  if (bundle.status === 'ERROR' || bundle.status === 'UNAVAILABLE') {
    return <Alert type={bundle.status === 'ERROR' ? 'error' : 'warning'} showIcon title={bundle.metadata.reason} />;
  }
  const entities = query.operation === 'FindEntities' ? bundle.data.entities : [];
  const events = query.operation === 'FindEntities' ? [] : bundle.data.events;
  const next = bundle.metadata.next_offset;
  return <>
    {query.operation === 'ExpandEntity' && <p className="kg-muted">Sự kiện liên quan · {bundle.data.entities[0]?.props.identity_value}</p>}
    {bundle.status === 'PARTIAL' && <p className="kg-muted">Kết quả một phần · còn trang tiếp theo</p>}
    {events.length + entities.length === 0 && <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="Không có kết quả." />}
    <ul className="kg-result-list">
      {events.map(row => <li key={row.props.record_id}>
        <button type="button" disabled={disabled} aria-current={selectedId === row.props.record_id}
          style={{ borderInlineStartColor: producers[row.props.source_event_type]?.[1] }} onClick={() => addEvent(row)}>
          <strong>{eventTypeLabel(row.props.source_event_type)}</strong>
          <span>{eventTime(row.props)}</span>
          <span>{context.sources.find(source => source.source_id === row.props.source_id)?.name ?? 'Nguồn chưa có tên'}</span>
        </button>
      </li>)}
      {entities.map(row => <li key={row.props.entity_id}>
        <button type="button" disabled={disabled} aria-current={selectedId === row.props.entity_id}
          style={{ borderInlineStartColor: '#10B981' }} onClick={() => addEntity(row)}>
          <strong>{row.props.identity_value}</strong>
          <span>{row.props.entity_type}</span>
          <span>{context.scopes.find(scope => scope.token === row.props.identity_scope)?.label ?? 'Scope đã ghi nhận'}</span>
        </button>
      </li>)}
    </ul>
    <div className="kg-paging">
      <Button size="small" disabled={disabled || query.offset === 0} onClick={() =>
        find({ ...query, offset: Math.max(0, query.offset - query.limit) })}>Trang trước</Button>
      <Button size="small" disabled={disabled || next === null || next <= query.offset} onClick={() =>
        next !== null && next > query.offset && find({ ...query, offset: next })}>Trang sau</Button>
    </div>
  </>;
}
