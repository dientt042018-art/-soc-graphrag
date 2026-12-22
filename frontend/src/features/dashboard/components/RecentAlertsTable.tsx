import { Card, Table } from 'antd';
import type { TableColumnsType } from 'antd';
import type { DashboardSummary } from '../dashboard.types';

type AlertRow = DashboardSummary['recent_alerts'][number];
const date = new Intl.DateTimeFormat('vi-VN', { dateStyle: 'short', timeStyle: 'medium' });
const value = (text: string | number | null) => text ?? '—';
const columns: TableColumnsType<AlertRow> = [
  { title: 'Thời gian', dataIndex: 'event_time', width: '15%', render: (time: number | null) => time === null ? '—' : date.format(time) },
  { title: 'Signature', dataIndex: 'signature', width: '32%', render: value },
  { title: 'Severity', dataIndex: 'severity', width: '9%', render: value },
  { title: 'Nguồn', dataIndex: 'source', width: '18%', render: value },
  { title: 'IP nguồn', dataIndex: 'source_ip', width: '13%', render: (ip: string | null) => <code>{value(ip)}</code> },
  { title: 'IP đích', dataIndex: 'destination_ip', width: '13%', render: (ip: string | null) => <code>{value(ip)}</code> },
];

export function RecentAlertsTable({ rows }: { rows: AlertRow[] }) {
  return (
    <Card title="Recent Security Alerts" size="small">
      <Table size="small" rowKey="event_id" columns={columns} dataSource={rows}
        pagination={false} tableLayout="fixed" locale={{ emptyText: 'Không có cảnh báo trong phạm vi này' }} />
    </Card>
  );
}
