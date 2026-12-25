import { Alert, Button, ConfigProvider, Input, Select, Skeleton, Table } from 'antd';
import { X } from 'lucide-react';
import { useEffect, useRef, useState } from 'react';
import { EventFilters } from '../../../shared/components/evidence/EventFilters';
import { EventTable } from '../../../shared/components/evidence/EventTable';
import { EvidenceInspector } from '../../../shared/components/evidence/EvidenceInspector';
import { explore, type EntityNode, type EventNode, type EvidenceBundle, type ExplorerContext, type ExplorerOperation } from '../../../shared/api/explorer.api';

type EventQuery = Extract<ExplorerOperation, { operation: 'FindEvents' }>;
type GroupQuery = (EventQuery & { filters: { source_event_type: string } }) |
  Extract<ExplorerOperation, { operation: 'FindEntities' }>;

export function OverviewGroupPanel({ name, producer, count, accent, context, initial, close }: {
  name: string; producer?: string; count: number; accent: string;
  context: ExplorerContext; initial: GroupQuery; close: () => void;
}) {
  const [query, setQuery] = useState(initial);
  const [previous, setPrevious] = useState<number[]>([]);
  const [result, setResult] = useState<EvidenceBundle | null>(null);
  const [error, setError] = useState(false);
  const [attempt, retry] = useState(0);
  const [value, setValue] = useState('');
  const [scope, setScope] = useState<string>();
  const [detail, setDetail] = useState<EventNode | null>(null);
  const trigger = useRef<HTMLElement | null>(null);

  useEffect(() => {
    if (detail) return;
    const escape = (event: KeyboardEvent) => {
      if (event.key === 'Escape' && !event.defaultPrevented) close();
    };
    window.addEventListener('keydown', escape);
    return () => window.removeEventListener('keydown', escape);
  }, [close, detail]);

  useEffect(() => {
    const controller = new AbortController();
    void explore(query, context, controller.signal).then(bundle => {
      if (controller.signal.aborted) return;
      const wrongGroup = query.operation === 'FindEvents'
        ? bundle.data.events.some(row => row.props.source_event_type !== query.filters.source_event_type ||
            (query.filters.source_id && row.props.source_id !== query.filters.source_id))
        : bundle.data.entities.some(row => row.props.entity_type !== query.entity_type ||
            (query.scope && row.props.identity_scope !== query.scope));
      if (wrongGroup || bundle.status === 'ERROR' || bundle.status === 'UNAVAILABLE') setError(true);
      else setResult(bundle);
    }).catch(() => { if (!controller.signal.aborted) setError(true); });
    return () => controller.abort();
  }, [query, context, attempt]);

  function update(next: GroupQuery, history: number[]) {
    setResult(null);
    setError(false);
    setPrevious(history);
    setQuery(next);
  }

  const events = query.operation === 'FindEvents';
  const rows = events ? result?.data.events.length : result?.data.entities.length;
  const next = result?.metadata.next_offset;
  const back = previous.at(-1);
  const scopeLabels = new Map(context.scopes.map(row => [row.token, row.label]));
  return <><ConfigProvider componentSize="small">
    <aside className="kg-overview-browser" aria-label={name} aria-busy={!result && !error}>
      <header>
        <Button type="text" aria-label="Đóng bảng nhóm" icon={<X size={16} />} onClick={close} />
        <h2 style={{ borderInlineStartColor: accent }}>{name}</h2>
        <p>{[producer, `Tổng nhóm: ${count.toLocaleString()} ${events ? 'sự kiện' : 'thực thể'}`].filter(Boolean).join(' · ')}</p>
      </header>
      <div className="kg-overview-browser-body">
        <details>
          <summary>Tìm kiếm và bộ lọc</summary>
          {initial.operation === 'FindEvents' ?
            <EventFilters context={context} fixedEventType={initial.filters.source_event_type}
              apply={filters => update({ ...initial, filters: { ...filters, source_event_type: initial.filters.source_event_type } }, [])} /> :
            <form className="kg-group-entity-filters" onSubmit={event => {
              event.preventDefault();
              update({ ...initial, value: value.trim() || undefined, scope }, []);
            }}>
              <Input aria-label="Giá trị định danh" placeholder="Khớp chính xác" allowClear maxLength={256}
                value={value} onChange={event => setValue(event.target.value)} />
              <Select aria-label="Verified Scope" placeholder="Tất cả scope" allowClear value={scope} onChange={setScope}
                options={context.scopes.map(row => ({ value: row.token, label: row.label }))} />
              <Button htmlType="submit">Tìm kiếm</Button>
            </form>}
        </details>
        {error ? <Alert type="error" title="Không thể tải danh sách nhóm."
          action={<Button onClick={() => { setError(false); retry(n => n + 1); }}>Thử lại</Button>} />
          : !result ? <Skeleton active aria-label="Đang tải danh sách" />
          : events ? <EventTable events={result.data.events} open={(event, button) => {
            trigger.current = button;
            setDetail(event);
          }} />
          : <Table<EntityNode> size="small" tableLayout="fixed" pagination={false}
            rowKey={row => row.props.entity_id} dataSource={result.data.entities}
            locale={{ emptyText: 'Không có thực thể khớp bộ lọc.' }}
            columns={[
              { title: 'Định danh', width: '45%', render: (_, row) => row.props.identity_value },
              { title: 'Scope', render: (_, row) => scopeLabels.get(row.props.identity_scope) ?? row.props.identity_scope },
            ]} />}
      </div>
      <footer>
        <span aria-live="polite">{rows ? `${query.offset + 1}–${query.offset + rows}` : rows === 0 ? '0 kết quả' : ''}</span>
        <Button disabled={!result || back === undefined} onClick={() => {
          if (back !== undefined) update({ ...query, offset: back }, previous.slice(0, -1));
        }}>Trang trước</Button>
        <Button disabled={next == null || next <= query.offset} onClick={() => {
          if (next != null && next > query.offset) update({ ...query, offset: next }, [...previous, query.offset]);
        }}>Trang sau</Button>
      </footer>
    </aside>
  </ConfigProvider>
  {detail && <EvidenceInspector graphPreview key={detail.props.record_id} event={detail} context={context} onClose={() => {
    setDetail(null);
    requestAnimationFrame(() => {
      if (trigger.current?.isConnected) trigger.current.focus();
    });
  }} />}
  </>;
}
