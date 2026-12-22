import { Button, Input, Select } from 'antd';
import { RefreshCw, Search } from 'lucide-react';
import type { Environment, RegistryStatus } from '../data-sources.types';

export function SourceFilters({ environments, environment, selectEnvironment, search, setSearch, status, setStatus, refresh, disabled }: {
  environments: Environment[];
  environment: string;
  selectEnvironment: (id: string) => void;
  search: string;
  setSearch: (value: string) => void;
  status: RegistryStatus | 'ALL';
  setStatus: (value: RegistryStatus | 'ALL') => void;
  refresh: () => void;
  disabled: boolean;
}) {
  return <div className="sources-filters">
    <div>
      <label htmlFor="source-environment">Environment</label>
      <Select id="source-environment" placeholder="Chọn Environment" value={environment || undefined}
        disabled={disabled || !environments.length} onChange={selectEnvironment}
        options={environments.map(row => ({
          value: row.environment_id, label: row.status === 'DISABLED' ? `${row.name} (Disabled)` : row.name,
        }))} />
    </div>
    <div>
      <label htmlFor="source-search">Tìm nguồn</label>
      <Input id="source-search" placeholder="Tên, producer hoặc loại nguồn" prefix={<Search size={15} />}
        allowClear value={search} onChange={event => setSearch(event.target.value)} />
    </div>
    <div>
      <label htmlFor="source-status">Trạng thái</label>
      <Select id="source-status" value={status} onChange={setStatus} options={[
        { value: 'ALL', label: 'All statuses' },
        { value: 'ACTIVE', label: 'Active' },
        { value: 'DISABLED', label: 'Disabled' },
      ]} />
    </div>
    <Button icon={<RefreshCw size={16} />} disabled={disabled} onClick={refresh}>Làm mới</Button>
  </div>;
}
