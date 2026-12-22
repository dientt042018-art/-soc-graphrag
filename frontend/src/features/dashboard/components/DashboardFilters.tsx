import { DatePicker, Select } from 'antd';
import type { DashboardFilter, Environment } from '../dashboard.types';

export function DashboardFilters({ environments, filter, onChange }: {
  environments: Environment[];
  filter: DashboardFilter;
  onChange: (filter: DashboardFilter) => void;
}) {
  return (
    <div className="dashboard-filters">
      <label>
        <span>Môi trường</span>
        <Select
          aria-label="Môi trường" value={filter.environmentId}
          virtual={false}
          options={environments.map(({ environment_id, name }) => ({ value: environment_id, label: name }))}
          onChange={environmentId => onChange({ ...filter, environmentId })}
        />
      </label>
      <div>
        <span>Khoảng ngày (giờ địa phương)</span>
        <DatePicker.RangePicker
          placeholder={['Ngày bắt đầu', 'Ngày kết thúc']}
          onChange={range => onChange({
            ...filter,
            startMs: range?.[0]?.startOf('day').valueOf(),
            endMs: range?.[1]?.endOf('day').valueOf(),
          })}
        />
      </div>
    </div>
  );
}
