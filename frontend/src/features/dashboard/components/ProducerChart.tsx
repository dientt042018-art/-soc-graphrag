import { Card, Empty } from 'antd';
import { Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import type { DashboardSummary } from '../dashboard.types';

const labels: ReadonlyMap<string, string> = new Map([
  ['apache_access', 'Apache Access'],
  ['linux_audit', 'Linux Audit'],
  ['openssh', 'OpenSSH'],
  ['suricata', 'Suricata'],
]);
const displayLabel = (value: string) => labels.get(value) ?? value;

export function ProducerChart({ rows }: { rows: DashboardSummary['producer_distribution'] }) {
  return (
    <Card title="Events by Producer" size="small">
      {rows.length ? (
        <ResponsiveContainer width="100%" height={208} minWidth={0}>
          <BarChart data={rows}>
            <CartesianGrid vertical={false} stroke="var(--color-border)" />
            <XAxis dataKey="producer" minTickGap={10} tickSize={3}
              stroke="var(--color-border)" tick={{ fill: 'var(--dashboard-axis)' }} tickFormatter={displayLabel} />
            <YAxis allowDecimals={false} width={38} tickSize={3} stroke="var(--color-border)" tick={{ fill: 'var(--dashboard-axis)' }} />
            <Tooltip labelFormatter={value => displayLabel(String(value))}
              cursor={{ fill: 'var(--dashboard-hover)', fillOpacity: 0.75 }} />
            <Bar dataKey="count" name="Sự kiện" fill="var(--dashboard-producer)"
              maxBarSize={34} radius={[3, 3, 0, 0]} isAnimationActive={false} />
          </BarChart>
        </ResponsiveContainer>
      ) : <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="Không có sự kiện" />}
    </Card>
  );
}
