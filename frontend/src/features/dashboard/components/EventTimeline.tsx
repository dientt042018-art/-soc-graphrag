import { Card, Empty } from 'antd';
import { Bar, BarChart, CartesianGrid, Legend, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import type { DashboardSummary } from '../dashboard.types';

const tick = new Intl.DateTimeFormat('vi-VN', { dateStyle: 'short', timeStyle: 'short' });

export function EventTimeline({ timeline, missing }: {
  timeline: DashboardSummary['event_timeline'];
  missing: number;
}) {
  const data = timeline.map(row => ({
    ...row,
    other_events: row.total_events - row.security_alerts,
  }));

  return (
    <Card title="Event Timeline" size="small">
      {data.some(row => row.total_events > 0) ? (
        <ResponsiveContainer width="100%" height={218} minWidth={0}>
          <BarChart data={data}>
            <CartesianGrid vertical={false} stroke="var(--color-border)" />
            <XAxis dataKey="bucket_start_ms" tickFormatter={value => tick.format(value)}
              minTickGap={26} tickSize={3} stroke="var(--color-border)" tick={{ fill: 'var(--dashboard-axis)' }} />
            <YAxis allowDecimals={false} width={38} tickSize={3} stroke="var(--color-border)" tick={{ fill: 'var(--dashboard-axis)' }} />
            <Tooltip labelFormatter={value => tick.format(Number(value))}
              cursor={{ fill: 'var(--dashboard-hover)', fillOpacity: 0.75 }} />
            <Legend />
            <Bar dataKey="other_events" name="General Events" stackId="events"
              fill="var(--dashboard-general)" isAnimationActive={false} />
            <Bar dataKey="security_alerts" name="Security Alerts" stackId="events"
              fill="var(--color-warning)" isAnimationActive={false} />
          </BarChart>
        </ResponsiveContainer>
      ) : <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="Không có sự kiện có thời gian trong phạm vi này" />}
      {missing > 0 && <p className="dashboard-muted">Sự kiện thiếu thời gian: {missing.toLocaleString('vi-VN')}</p>}
    </Card>
  );
}
