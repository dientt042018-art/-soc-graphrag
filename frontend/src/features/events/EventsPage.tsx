import { Alert, Button, Card, Select, Skeleton, Space } from 'antd';
import { RefreshCw } from 'lucide-react';
import { useEffect, useRef, useState } from 'react';
import {
  getExplorerContext, type EventFilters as FilterValues, type EventNode, type EvidenceBundle, type ExplorerContext,
} from '../../shared/api/explorer.api';
import { EvidenceInspector } from '../../shared/components/evidence/EvidenceInspector';
import { EventFilters } from './components/EventFilters';
import { EventTable } from './components/EventTable';
import { findEvents } from './events.api';
import type { EventSearch } from './events.types';
import './events.css';

const FIRST_PAGE: EventSearch = { filters: {}, limit: 25, offset: 0, previous: [] };

export function EventsPage() {
  const [context, setContext] = useState<ExplorerContext | null>(null);
  const [search, setSearch] = useState<EventSearch>(FIRST_PAGE);
  const [result, setResult] = useState<EvidenceBundle | null>(null);
  const [error, setError] = useState('');
  const [revision, setRevision] = useState(0);
  const [selected, setSelected] = useState<EventNode | null>(null);
  const inspectorTrigger = useRef<HTMLElement | null>(null);

  useEffect(() => {
    if (context) return;
    const controller = new AbortController();
    getExplorerContext(controller.signal).then(value => {
      if (!controller.signal.aborted) setContext(value);
    }).catch(() => {
      if (!controller.signal.aborted) setError('Explorer chưa khả dụng. Kiểm tra API Explorer và runtime target đã xác minh.');
    });
    return () => controller.abort();
  }, [context, revision]);

  useEffect(() => {
    if (!context) return;
    const controller = new AbortController();
    findEvents(context, search, controller.signal).then(bundle => {
      if (!controller.signal.aborted) setResult(bundle);
    }).catch(() => {
      if (!controller.signal.aborted) setError('Không thể tìm sự kiện qua Explorer.');
    });
    return () => controller.abort();
  }, [context, search, revision]);

  function update(next: EventSearch) {
    setSelected(null);
    setResult(null);
    setError('');
    setSearch(next);
  }

  function refresh() {
    update({ ...search, offset: 0, previous: [] });
    setRevision(value => value + 1);
  }

  function apply(filters: FilterValues) {
    update({ ...search, filters, offset: 0, previous: [] });
  }

  function closeInspector() {
    const trigger = inspectorTrigger.current;
    setSelected(null);
    requestAnimationFrame(() => {
      if (trigger?.isConnected) trigger.focus();
    });
  }

  const loading = !error && !result;
  const blocked = result?.status === 'UNAVAILABLE' || result?.status === 'ERROR';
  const next = result?.metadata.next_offset;
  const names = new Map(context?.sources.map(source => [source.source_id, source.name]));
  const events = result?.data.events ?? [];
  return <section className="events-page" aria-labelledby="events-title">
    <div className="events-heading">
      <h1 id="events-title">Events</h1>
      <Button icon={<RefreshCw size={16} />} onClick={refresh}>Làm mới</Button>
    </div>
    <p className="event-muted">Chỉ hiển thị sự kiện đã lập graph trong môi trường của Explorer.</p>
    {context && <Card size="small"><EventFilters context={context} apply={apply} /></Card>}
    {error && <Alert type="error" showIcon title={error} />}
    {blocked && <Alert type={result.status === 'ERROR' ? 'error' : 'warning'} showIcon
      title={`${result.status} · ${result.metadata.reason}`} />}
    {result?.status === 'PARTIAL' && <Alert type="info" showIcon title="Kết quả còn trang tiếp theo." />}
    <Card size="small" aria-busy={loading}>
      {loading && <Skeleton active aria-label="Đang tải sự kiện" />}
      {!loading && !error && !blocked && result &&
        <EventTable events={events} names={names} open={(event, trigger) => {
          inspectorTrigger.current = trigger;
          setSelected(event);
        }} />}
      {context && <div className="event-pagination">
        <span className="event-muted">{result && !blocked ?
          `Trang ${search.previous.length + 1} · ${events.length} sự kiện` : ''}</span>
        <Space wrap>
          <Select aria-label="Số sự kiện mỗi trang" value={search.limit}
            options={[10, 25, 50].map(value => ({ value, label: `${value} / trang` }))}
            onChange={limit => update({ ...search, limit, offset: 0, previous: [] })} />
          <Button disabled={loading || search.previous.length === 0} onClick={() => update({
            ...search, offset: search.previous.at(-1) ?? 0, previous: search.previous.slice(0, -1),
          })}>Trang trước</Button>
          <Button disabled={blocked || next == null || next <= search.offset} onClick={() => {
            if (next != null && next > search.offset) {
              update({ ...search, offset: next, previous: [...search.previous, search.offset] });
            }
          }}>Trang sau</Button>
        </Space>
      </div>}
    </Card>
    {selected && context && <EvidenceInspector key={selected.props.record_id}
      event={selected} context={context} onClose={closeInspector} />}
  </section>;
}
