import { Button, DatePicker, Input, Segmented, Select } from 'antd';
import { Search } from 'lucide-react';
import { useState } from 'react';
import { entityTypes, type EntityType, type EventFilters, type ExplorerContext } from '../../../shared/api/explorer.api';
import { eventTypeLabel } from '../../../shared/components/evidence/EventOverview';
import type { SearchOperation } from '../hooks/useGraphExplorer';

export function GraphSearchPanel({ context, busy, find, overview = false }: {
  context: ExplorerContext; busy: boolean; find: (query: SearchOperation) => void; overview?: boolean;
}) {
  const [mode, setMode] = useState<'Event' | 'Entity'>('Event');
  const [filters, setFilters] = useState<EventFilters>({});
  const [scope, setScope] = useState<string>();
  const [entityType, setEntityType] = useState<EntityType>('IPAddress');
  const [value, setValue] = useState('');

  return <form className="kg-search" onSubmit={event => {
    event.preventDefault();
    if (busy) return;
    if (mode === 'Event') find({ operation: 'FindEvents', filters: { ...filters, scope }, limit: 25, offset: 0 });
    else find({ operation: 'FindEntities', entity_type: entityType, value: value.trim() || undefined, scope, limit: 25, offset: 0 });
  }}>
    {!overview && <Segmented aria-label="Chế độ tìm kiếm" value={mode} onChange={setMode} options={['Event', 'Entity']} />}
    <div className="kg-filters">
      <label>Môi trường<Select aria-label="Môi trường" value={context.environment_id}
        options={[{ label: context.environment_name, value: context.environment_id }]} /></label>
      {mode === 'Event' ? <>
        <label>Nguồn<Select aria-label="Nguồn" allowClear virtual={false} placeholder="Tất cả nguồn"
          value={filters.source_id} options={context.sources.map(source => ({ label: source.name, value: source.source_id }))}
          onChange={source_id => setFilters(previous => ({ ...previous, source_id }))} /></label>
        <label>Loại sự kiện<Select aria-label="Loại sự kiện" allowClear virtual={false} placeholder="Tất cả loại"
          value={filters.source_event_type} options={context.event_types.map(value => ({ label: eventTypeLabel(value), value }))}
          onChange={source_event_type => setFilters(previous => ({ ...previous, source_event_type }))} /></label>
        <label className="kg-date">Khoảng ngày (giờ địa phương)<DatePicker.RangePicker
          placeholder={['Ngày bắt đầu', 'Ngày kết thúc']}
          onChange={range => setFilters(previous => ({ ...previous,
            start_ms: range?.[0]?.startOf('day').valueOf(), end_ms: range?.[1]?.endOf('day').valueOf(),
          }))} /></label>
      </> : <>
        <label>Loại thực thể<Select aria-label="Loại thực thể" value={entityType} virtual={false}
          options={entityTypes.map(value => ({ value, label: value }))} onChange={setEntityType} /></label>
        <label>Giá trị thực thể<Input value={value} maxLength={256} placeholder="Khớp chính xác"
          onChange={event => setValue(event.target.value)} /></label>
      </>}
      <label>Verified scope<Select aria-label="Verified scope" allowClear virtual={false} placeholder="Tất cả scope"
        value={scope} options={context.scopes.map(scope => ({ value: scope.token, label: scope.label }))}
        onChange={setScope} /></label>
      <Button type="primary" htmlType="submit" icon={<Search size={15} />} loading={busy}>
        {overview ? 'Áp dụng bộ lọc' : 'Tìm kiếm'}
      </Button>
    </div>
  </form>;
}
