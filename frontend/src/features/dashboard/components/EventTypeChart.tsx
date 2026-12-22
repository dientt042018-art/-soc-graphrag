import { Card, Empty } from 'antd';
import { Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import type { DashboardSummary } from '../dashboard.types';

const labels: ReadonlyMap<string, string> = new Map([
  ['alert', 'Security Alert'],
  ['dns', 'DNS'],
  ['flow', 'Network Flow'],
  ['http_request', 'HTTP Request'],
  ['ssh_login_accepted', 'SSH Login Success'],
  ['user_acct', 'User Account'],
  ['user_auth', 'User Authentication'],
  ['user_start', 'User Session Start'],
]);
const displayLabel = (value: string) => labels.get(value) ?? value;

export function EventTypeChart({ rows }: { rows: DashboardSummary['event_types'] }) {
  return (
    <Card title="Event Type Distribution" size="small">
      {rows.length ? (
        <ResponsiveContainer width="100%" height={Math.max(208, rows.length * 22 + 32)} minWidth={0}>
          <BarChart data={rows} layout="vertical">
            <CartesianGrid horizontal={false} stroke="var(--color-border)" />
            <XAxis type="number" allowDecimals={false} tickSize={3}
              stroke="var(--color-border)" tick={{ fill: 'var(--dashboard-axis)' }} />
            <YAxis type="category" dataKey="event_type" width={130} interval={0}
              tickSize={0} tickMargin={8} stroke="var(--color-border)" tick={{ fill: 'var(--dashboard-axis)' }} tickFormatter={displayLabel} />
            <Tooltip labelFormatter={value => displayLabel(String(value))}
              cursor={{ fill: 'var(--dashboard-hover)', fillOpacity: 0.75 }} />
            <Bar dataKey="count" name="Sự kiện" fill="var(--dashboard-general)"
              maxBarSize={14} radius={[0, 3, 3, 0]} isAnimationActive={false} />
          </BarChart>
        </ResponsiveContainer>
      ) : <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="Không có sự kiện" />}
    </Card>
  );
}
