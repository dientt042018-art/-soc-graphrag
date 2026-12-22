import { Alert, Button, Card, Empty, Skeleton } from 'antd';
import { RefreshCw } from 'lucide-react';
import { useEffect, useState } from 'react';
import { DashboardFilters } from './components/DashboardFilters';
import { EventTimeline } from './components/EventTimeline';
import { EventTypeChart } from './components/EventTypeChart';
import { GraphOverview } from './components/GraphOverview';
import { ProducerChart } from './components/ProducerChart';
import { RecentAlertsTable } from './components/RecentAlertsTable';
import { SummaryCards } from './components/SummaryCards';
import { getEnvironments, getSummary } from './dashboard.api';
import type { DashboardFilter, DashboardSummary, Environment } from './dashboard.types';
import './dashboard.css';

const diagnosticLabels: Record<string, string> = {
  GRAPH_TARGET_UNCONFIGURED: 'Môi trường chưa có graph target được ghi nhận.',
  GRAPH_TARGET_AMBIGUOUS: 'Có nhiều graph target hoặc phiên bản policy. Chưa thể xác định target duy nhất.',
  GRAPH_SYNC_PENDING: 'Graph target còn giao dịch đồng bộ chưa được xác nhận.',
  GRAPH_UNAVAILABLE: 'Không thể kết nối hoặc xác minh graph target.',
  MAPPING_CATALOG_UNAVAILABLE: 'Không thể đọc danh mục mapping.',
  UNVERIFIED_MAPPING_REFERENCE: 'Một số sự kiện có mapping reference chưa xác minh được và được nhóm vào Unknown.',
};

export function DashboardPage() {
  const [environments, setEnvironments] = useState<Environment[] | null>(null);
  const [filter, setFilter] = useState<DashboardFilter | null>(null);
  const [data, setData] = useState<DashboardSummary | null>(null);
  const [error, setError] = useState('');
  const [revision, setRevision] = useState(0);

  useEffect(() => {
    if (environments !== null) return;
    const controller = new AbortController();
    getEnvironments(controller.signal).then(items => {
      if (controller.signal.aborted) return;
      const active = items.filter(item => item.status === 'ACTIVE');
      setEnvironments(active);
      if (active[0]) setFilter({ environmentId: active[0].environment_id });
    }).catch(() => {
      if (!controller.signal.aborted) setError('Không thể tải danh sách môi trường.');
    });
    return () => controller.abort();
  }, [environments, revision]);

  useEffect(() => {
    if (!filter) return;
    const controller = new AbortController();
    getSummary(filter, controller.signal).then(result => {
      if (!controller.signal.aborted) setData(result);
    }).catch(() => {
      if (!controller.signal.aborted) setError('Không thể tải số liệu Dashboard. Hãy thử làm mới.');
    });
    return () => controller.abort();
  }, [filter, revision]);

  function changeFilter(next: DashboardFilter) {
    setData(null);
    setError('');
    setFilter(next);
  }

  function refresh() {
    setData(null);
    setError('');
    setRevision(value => value + 1);
  }

  const loading = !error && (environments === null || (filter !== null && data === null));
  return (
    <section className="dashboard" aria-labelledby="dashboard-title" aria-busy={loading}>
      <div className="dashboard-heading">
        <h1 id="dashboard-title">Dashboard</h1>
        <Button icon={<RefreshCw size={16} aria-hidden />} onClick={refresh} loading={loading}>Làm mới</Button>
      </div>
      {environments && filter &&
        <DashboardFilters environments={environments} filter={filter} onChange={changeFilter} />}
      {loading && <Card><Skeleton active aria-label="Đang tải Dashboard" /></Card>}
      {error && <Alert type="error" showIcon title={error} />}
      {environments?.length === 0 && <Empty description="Không có môi trường đang hoạt động" />}
      {data && (
        <>
          {data.diagnostics.length > 0 && (
            <Alert type="warning" showIcon title="Một phần dữ liệu chưa khả dụng"
              description={data.diagnostics.map(code => diagnosticLabels[code] ?? code).join(' ')} />
          )}
          <SummaryCards summary={data.summary} />
          {data.summary.normalized_events === 0 && <Empty description="Không có sự kiện trong phạm vi đã chọn" />}
          <EventTimeline timeline={data.event_timeline} missing={data.time_range.missing_event_time} />
          <div className="dashboard-distributions">
            <EventTypeChart rows={data.event_types} />
            <ProducerChart rows={data.producer_distribution} />
          </div>
          <RecentAlertsTable rows={data.recent_alerts} />
          <GraphOverview graph={data.graph_overview} />
        </>
      )}
    </section>
  );
}
