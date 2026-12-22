import { Button, DatePicker, Select } from 'antd';
import { useState } from 'react';
import type { Environment, Filters } from '../types/graphragTypes';

export function AdvancedFilters({ environment, applied, apply, disabled }: {
  environment: Environment; applied: Filters; apply: (value: Filters) => void; disabled: boolean;
}) {
  const [draft, edit] = useState(applied);
  const [dateKey, setDateKey] = useState(0);
  const scopes = [...new Set(environment.sources.filter(s => !draft.source_ids.length || draft.source_ids.includes(s.id))
    .flatMap(s => s.scopes))].sort();
  return <div className="rag-filters">
    <label>Nguồn dữ liệu<Select mode="multiple" aria-label="Nguồn dữ liệu" value={draft.source_ids}
      placeholder="Tất cả nguồn được cấp quyền" disabled={disabled} maxTagCount="responsive"
      options={environment.sources.map(source => ({ label: source.name, value: source.id }))}
      onChange={source_ids => edit({ ...draft, source_ids, scope: undefined })} /></label>
    <label>Verified scope<Select allowClear virtual={false} aria-label="Verified scope" value={draft.scope}
      placeholder="Tự xác định khi đủ căn cứ" disabled={disabled}
      options={scopes.map(value => ({ value, label: value.split(':').slice(-2).join(' · ') }))}
      onChange={scope => edit({ ...draft, scope })} /></label>
    <label>Khoảng ngày (giờ địa phương)<DatePicker.RangePicker key={dateKey} disabled={disabled} allowEmpty={[true, true]}
      placeholder={['Ngày bắt đầu', 'Ngày kết thúc']} onChange={range => edit({ ...draft, time: range ? {
        start_ms: range[0]?.startOf('day').valueOf(), end_ms: range[1]?.endOf('day').valueOf(),
      } : undefined })} /></label>
    <div className="rag-actions">
      <Button disabled={disabled} onClick={() => {
        const empty = { source_ids: [] };
        edit(empty);
        setDateKey(value => value + 1);
        apply(empty);
      }}>Đặt lại</Button>
      <Button type="primary" disabled={disabled} onClick={() => apply(draft)}>Áp dụng bộ lọc</Button>
    </div>
  </div>;
}
