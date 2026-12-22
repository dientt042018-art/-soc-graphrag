import { Alert, Button, DatePicker, Input, Select } from 'antd';
import { Search } from 'lucide-react';
import { useState } from 'react';
import type { EventFilters as Filters, ExplorerContext } from '../../../shared/api/explorer.api';
import { eventTypeLabel } from '../../../shared/components/evidence/EventOverview';

export function EventFilters({ context, apply }: { context: ExplorerContext; apply: (filters: Filters) => void }) {
  const [draft, setDraft] = useState<Filters>({});
  const needsScope = Boolean(draft.observed_ip?.trim() || draft.observed_account?.trim()) &&
    !draft.source_id && !draft.scope;

  return <form className="event-filters" onSubmit={event => {
    event.preventDefault();
    if (needsScope) return;
    apply({ ...draft, observed_ip: draft.observed_ip?.trim() || undefined,
      observed_account: draft.observed_account?.trim() || undefined });
  }}>
    <div className="event-filter-row">
      <label>Môi trường<Select aria-label="Môi trường" value={context.environment_id}
        options={[{ value: context.environment_id, label: context.environment_name }]} /></label>
      <label>Nguồn<Select aria-label="Nguồn" allowClear placeholder="Tất cả nguồn" virtual={false}
        value={draft.source_id}
        options={context.sources.map(source => ({ value: source.source_id, label: source.name }))}
        onChange={source_id => setDraft(previous => ({ ...previous, source_id }))} /></label>
      <label>Loại sự kiện<Select aria-label="Loại sự kiện" allowClear placeholder="Tất cả loại"
        virtual={false} value={draft.source_event_type}
        options={context.event_types.map(value => ({ value, label: eventTypeLabel(value) }))}
        onChange={source_event_type => setDraft(previous => ({ ...previous, source_event_type }))} /></label>
      <label className="event-date-filter">Khoảng ngày (giờ địa phương)<DatePicker.RangePicker placeholder={['Ngày bắt đầu', 'Ngày kết thúc']}
        onChange={range => setDraft(previous => ({ ...previous,
          start_ms: range?.[0]?.startOf('day').valueOf(), end_ms: range?.[1]?.endOf('day').valueOf(),
        }))} /></label>
    </div>
    <div className="event-filter-row">
      <label>IP quan sát<Input allowClear maxLength={256} value={draft.observed_ip ?? ''}
        onChange={event => setDraft({ ...draft, observed_ip: event.target.value })} /></label>
      <label>Tài khoản quan sát<Input allowClear maxLength={256} value={draft.observed_account ?? ''}
        onChange={event => setDraft({ ...draft, observed_account: event.target.value })} /></label>
      <label>Verified scope<Select aria-label="Verified scope" allowClear placeholder="Chọn khi cần"
        virtual={false} value={draft.scope}
        options={context.scopes.map(scope => ({ value: scope.token, label: scope.label }))}
        onChange={scope => setDraft(previous => ({ ...previous, scope }))} /></label>
      <Button type="primary" htmlType="submit" disabled={needsScope} icon={<Search size={16} />}>Tìm kiếm</Button>
    </div>
    {needsScope && <Alert type="warning" showIcon title="Chọn nguồn hoặc verified scope để tìm theo IP hoặc tài khoản." />}
  </form>;
}
