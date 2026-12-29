import { Button, Empty, Space, Table, Tag, Tooltip } from 'antd';
import { Ban, Eye, Pencil } from 'lucide-react';
import type { RegistryStatus, Source } from '../data-sources.types';

const dates = new Intl.DateTimeFormat('vi-VN', { dateStyle: 'short', timeStyle: 'medium' });

export function formatSourceTime(value: string) {
  return dates.format(new Date(value));
}

export function SourceStatus({ status }: { status: RegistryStatus }) {
  return <Tag color={status === 'ACTIVE' ? 'green' : 'default'}>{status === 'ACTIVE' ? 'Active' : 'Disabled'}</Tag>;
}

export function SourceTable({ rows, loading, empty, page, setPage, view, edit, disable }: {
  rows: Source[];
  loading: boolean;
  empty: string;
  page: number;
  setPage: (value: number) => void;
  view: (row: Source) => void;
  edit?: (row: Source) => void;
  disable?: (row: Source) => void;
}) {
  const pageSize = 10;
  return <Table<Source> className="sources-table" size="middle" rowKey="source_id" dataSource={rows}
    loading={loading} locale={{ emptyText: <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description={empty} /> }}
    pagination={{ current: Math.min(page, Math.max(1, Math.ceil(rows.length / pageSize))), pageSize,
      showSizeChanger: false, hideOnSinglePage: true, onChange: setPage }}
    columns={[
      { title: 'Source Name', key: 'name', width: '27%', render: (_, row) =>
        <Button type="link" className="source-name" onClick={() => view(row)}>{row.name}</Button> },
      { title: 'Producer Hint', dataIndex: 'producer_hint', render: value => value || '—' },
      { title: 'Source Type Hint', dataIndex: 'source_type_hint', render: value => value || '—' },
      { title: 'Status', dataIndex: 'status', width: 105, render: (status: RegistryStatus) => <SourceStatus status={status} /> },
      { title: 'Updated At', dataIndex: 'updated_at', width: 140, render: formatSourceTime },
      { title: 'Actions', key: 'actions', width: 108, render: (_, row) => <Space size={0} wrap>
        <Tooltip title="Xem chi tiết"><Button type="text" size="small" aria-label={`Xem chi tiết ${row.name}`}
          icon={<Eye size={15} />} onClick={() => view(row)} /></Tooltip>
        {edit && <Tooltip title="Chỉnh sửa"><Button type="text" size="small" aria-label={`Chỉnh sửa ${row.name}`}
          icon={<Pencil size={15} />} onClick={() => edit(row)} /></Tooltip>}
        {disable && <Tooltip title={row.status === 'ACTIVE' ? 'Vô hiệu hóa' : 'Nguồn đã vô hiệu hóa'}>
          <Button type="text" size="small" danger disabled={row.status !== 'ACTIVE'}
            aria-label={`Vô hiệu hóa ${row.name}`} icon={<Ban size={15} />} onClick={() => disable(row)} />
        </Tooltip>}
      </Space> },
    ]} />
}
