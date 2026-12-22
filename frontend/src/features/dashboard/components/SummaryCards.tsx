import { Card, Statistic } from 'antd';
import { Bell, Database, Layers, Network } from 'lucide-react';
import type { DashboardSummary } from '../dashboard.types';

export function SummaryCards({ summary }: { summary: DashboardSummary['summary'] }) {
  const items = [
    { title: 'Normalized Events', value: summary.normalized_events, icon: Layers },
    { title: 'Security Alerts', value: summary.security_alerts, icon: Bell },
    { title: 'Graph Events', value: summary.graph_events, icon: Network },
    { title: 'Data Sources', value: summary.data_sources, icon: Database },
  ];

  return (
    <div className="dashboard-kpis">
      {items.map(({ title, value, icon: Icon }) => (
        <Card key={title} size="small">
          <Statistic title={<span className="dashboard-stat-title"><Icon size={16} aria-hidden />{title}</span>}
            value={value ?? '—'} />
        </Card>
      ))}
    </div>
  );
}
