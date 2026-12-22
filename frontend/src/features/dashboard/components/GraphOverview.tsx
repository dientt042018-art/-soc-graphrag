import { Card, Statistic } from 'antd';
import type { DashboardSummary } from '../dashboard.types';

export function GraphOverview({ graph }: { graph: DashboardSummary['graph_overview'] }) {
  return (
    <Card title="Knowledge Graph Overview" size="small">
      {graph ? (
        <>
          <p className="dashboard-muted">Toàn bộ graph target của môi trường, mọi thời điểm.</p>
          <div className="dashboard-graph-stats">
            <Statistic title="Events" value={graph.events} />
            <Statistic title="Entities" value={graph.entities} />
            <Statistic title="Relationships" value={graph.relationships} />
          </div>
        </>
      ) : <p className="dashboard-muted">Chưa có số liệu từ graph target đã xác minh.</p>}
    </Card>
  );
}
