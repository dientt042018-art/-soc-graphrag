import { Alert, Card, Empty, Select, Skeleton, Table, Tag } from 'antd';
import {
  ArrowRight, Boxes, Cable, Database, GitFork, HardDrive, Radio, ShieldAlert, Workflow,
} from 'lucide-react';
import { useEffect, useRef, useState } from 'react';
import { listEnvironments } from '../data-sources/data-sources.api';
import type { Environment } from '../data-sources/data-sources.types';
import { getPipelineSummary } from './pipeline.api';
import type { PipelineCounts, PipelineStatus, PipelineSummary } from './pipeline.types';
import './pipeline.css';

const intervalMs = 10_000;
const numberFormat = new Intl.NumberFormat('vi-VN');
const timeFormat = new Intl.DateTimeFormat('vi-VN', { dateStyle: 'short', timeStyle: 'medium' });
const formatCount = (count: number | null) => count === null ? '—' : numberFormat.format(count);
const formatTime = (time: string) => timeFormat.format(new Date(time));

const metrics = [
  { key: 'raw_records', title: 'Raw Records', icon: HardDrive, note: 'Bản ghi gốc đã lưu' },
  { key: 'normalized_events', title: 'Normalized Events', icon: Database, note: 'Sự kiện chuẩn hóa đã lưu' },
  { key: 'graph_events', title: 'Graph Events', icon: GitFork, note: 'Event trên graph v2.1 đã xác minh target' },
  { key: 'quarantined_records', title: 'Quarantined Records', icon: ShieldAlert, note: 'Quarantine có liên kết bản ghi gốc' },
] as const;

const stages = {
  sources: { name: 'Data Sources', icon: Boxes },
  gateway: { name: 'Acquisition Gateway', icon: Radio },
  kafka: { name: 'Kafka', icon: Cable },
  raw: { name: 'Raw Log Storage', icon: HardDrive },
  normalization: { name: 'Parsing & Normalization', icon: Workflow },
  normalized: { name: 'Normalized Storage', icon: Database },
  graph: { name: 'Knowledge Graph', icon: GitFork },
} as const;

const serviceNames: Record<string, string> = {
  gateway: 'Acquisition Gateway', kafka: 'Kafka', worker: 'Processing Worker', sqlite: 'SQLite', neo4j: 'Neo4j',
};

const colors: Record<PipelineStatus['status'], string> = {
  HEALTHY: 'success', DEGRADED: 'warning', UNAVAILABLE: 'error', UNKNOWN: 'default',
};
const healthLabels: Record<PipelineStatus['status'], string> = {
  HEALTHY: 'Healthy', DEGRADED: 'Degraded', UNAVAILABLE: 'Unavailable', UNKNOWN: 'Unknown',
};
const diagnostics: Record<string, string> = {
  GATEWAY_UNVERIFIED: 'Chưa xác minh được gateway.',
  GATEWAY_NOT_ACCEPTING: 'Gateway hiện chưa sẵn sàng tiếp nhận.',
  KAFKA_TOPIC_UNVERIFIED: 'Chưa xác minh được Kafka raw topic.',
  KAFKA_TOPIC_UNAVAILABLE: 'Không đọc được metadata của Kafka raw topic.',
  WORKER_HEARTBEAT_UNAVAILABLE: 'Chưa có tín hiệu trạng thái Worker.',
  SQLITE_TELEMETRY_PARTIAL: 'Một phần số liệu SQLite chưa đọc được.',
  NEO4J_UNAVAILABLE: 'Không kết nối được Neo4j.',
  GRAPH_TARGET_UNCONFIGURED: 'Chưa có graph target cho môi trường này.',
  GRAPH_TARGET_AMBIGUOUS: 'Có nhiều graph target hoặc policy cho môi trường này.',
  GRAPH_TARGET_UNAVAILABLE: 'Không đọc hoặc xác minh được graph target.',
  GRAPH_SOURCE_MISMATCH: 'Graph có sự kiện ngoài danh sách nguồn đã đăng ký của môi trường.',
  RAW_RECORDS_UNAVAILABLE: 'Không đọc được số bản ghi gốc.',
  NORMALIZED_EVENTS_UNAVAILABLE: 'Không đọc được số sự kiện chuẩn hóa.',
  NORMALIZATION_COUNT_UNAVAILABLE: 'Không đọc được số bản ghi đã xử lý chuẩn hóa.',
  QUARANTINED_RECORDS_UNAVAILABLE: 'Không đọc được số bản ghi quarantine.',
  QUARANTINE_HISTORY_UNAVAILABLE: 'Không đọc được lịch sử quarantine.',
  NORMALIZATION_HISTORY_UNAVAILABLE: 'Không đọc được trạng thái lỗi chuẩn hóa.',
  GRAPH_SYNC_HISTORY_UNAVAILABLE: 'Không đọc được trạng thái lỗi đồng bộ graph.',
};
const errorStages = { QUARANTINE: 'Quarantine', NORMALIZATION: 'Normalization', GRAPH_SYNC: 'Graph Sync' };
const errorMessages: Record<string, string> = {
  MESSAGE_ID_CONFLICT: 'Message ID trùng với bản ghi gốc nhưng dữ liệu gửi lại khác.',
  NORMALIZATION_FAILED: 'Xử lý chuẩn hóa thất bại.',
  NORMALIZATION_RETRY_WAIT: 'Đang chờ lượt thử chuẩn hóa tiếp theo.',
  NORMALIZATION_HOLD: 'Kết quả chuẩn hóa đang ở trạng thái HOLD.',
  GRAPH_SYNC_FAILED: 'Đồng bộ sự kiện lên graph thất bại.',
  GRAPH_SYNC_RETRY_WAIT: 'Đang chờ lượt đồng bộ tiếp theo.',
  GRAPH_SYNC_COMMIT_UNKNOWN: 'Chưa xác nhận được kết quả commit trên graph.',
};

function StatusTag({ status }: { status: PipelineStatus['status'] }) {
  return <Tag color={colors[status]}>{healthLabels[status]}</Tag>;
}

function PipelineContent({ data }: { data: PipelineSummary }) {
  const sourceNames = new Map(data.source_statistics.map(source => [source.source_id, source.name]));
  return (
    <>
      {data.diagnostics.length > 0 && (
        <Alert type="warning" showIcon title="Một phần số liệu chưa khả dụng"
          description={data.diagnostics.map(code => diagnostics[code] ?? code).join(' ')} />
      )}
      <div className="pipeline-kpis">
        {metrics.map(({ key, title, icon: Icon, note }) => (
          <Card key={key} size="small">
            <div className="pipeline-metric-title"><Icon size={17} aria-hidden />{title}</div>
            <div className="pipeline-value">{formatCount(data.summary[key])}</div>
            <div className="pipeline-muted">{note}</div>
          </Card>
        ))}
      </div>

      <Card title="Pipeline Overview" size="small">
        <ol className="pipeline-flow">
          {data.stages.map((stage, index) => {
            const definition = stages[stage.id as keyof typeof stages];
            if (!definition) return null;
            const Icon = definition.icon;
            return (
              <li key={stage.id}>
                {index > 0 && <ArrowRight className="pipeline-arrow" size={15} aria-hidden />}
                <div className="pipeline-stage">
                  <div className="pipeline-stage-name"><Icon size={17} aria-hidden />{definition.name}</div>
                  <StatusTag status={stage.status} />
                  {stage.count !== null && (
                    <strong>{formatCount(stage.count)}{stage.id === 'normalization' && ' COMPLETED'}</strong>
                  )}
                  {stage.diagnostic && <span className="pipeline-muted">{diagnostics[stage.diagnostic]}</span>}
                </div>
              </li>
            );
          })}
        </ol>
      </Card>

      <Card title="Service Status" extra={<span className="pipeline-muted">Toàn hệ thống</span>} size="small">
        <ul className="pipeline-services">
          {data.services.map(service => (
            <li key={service.id}>
              <div><strong>{serviceNames[service.id]}</strong><StatusTag status={service.status} /></div>
              {service.diagnostic && <span className="pipeline-muted">{diagnostics[service.diagnostic]}</span>}
            </li>
          ))}
        </ul>
      </Card>

      <Card title="Processing by Data Source" size="small">
        <Table rowKey="source_id" dataSource={data.source_statistics} size="small"
          scroll={{ x: 600 }} pagination={{ pageSize: 10, hideOnSinglePage: true }}
          locale={{ emptyText: 'Môi trường chưa có nguồn đã đăng ký.' }}
          columns={[
            { title: 'Data Source', dataIndex: 'name' },
            ...metrics.map(({ key, title }) => ({
              title, key, align: 'right' as const,
              render: (_: unknown, row: { counts: PipelineCounts }) => formatCount(row.counts[key]),
            })),
          ]} />
        <p className="pipeline-muted pipeline-table-note">
          Quarantine chỉ gồm mục liên kết được với bản ghi gốc của môi trường đã chọn.
        </p>
      </Card>

      <Card title="Recent Processing Errors" size="small">
        <Table rowKey={row => [row.stage, row.record_reference, row.recorded_at, row.code].join('/')}
          dataSource={data.recent_errors} size="small" scroll={{ x: 820 }}
          pagination={false} locale={{ emptyText: 'Không có lỗi được ghi nhận trong các trạng thái đã đọc.' }}
          columns={[
            { title: 'Thời gian', dataIndex: 'recorded_at', render: formatTime },
            { title: 'Data Source', dataIndex: 'source_id', render: (id: string) => sourceNames.get(id) ?? id },
            { title: 'Công đoạn', render: (_, row) => errorStages[row.stage] },
            { title: 'Error Code', dataIndex: 'code' },
            { title: 'Thông tin', render: (_, row) => errorMessages[row.code] ?? 'Lỗi được lưu trong trạng thái xử lý.' },
            { title: 'Record Reference', dataIndex: 'record_reference' },
          ]} />
        <p className="pipeline-muted pipeline-table-note">
          Gateway và Kafka chưa lưu lịch sử lỗi ở dạng màn hình này có thể truy xuất.
          Bảng hiển thị quarantine có nguồn xác định và trạng thái lỗi chuẩn hóa hoặc đồng bộ còn lưu.
        </p>
      </Card>
    </>
  );
}

export function DataPipelinePage() {
  const [environments, setEnvironments] = useState<Environment[] | null>(null);
  const [environmentId, setEnvironmentId] = useState<string>();
  const [result, setResult] = useState<PipelineSummary>();
  const [error, setError] = useState(false);
  const pending = useRef<Promise<void> | null>(null);
  const data = result?.environment_id === environmentId ? result : undefined;

  useEffect(() => {
    let disposed = false;
    let timer: number | undefined;
    let request: AbortController | undefined;

    async function load(signal: AbortSignal) {
      if (environmentId) {
        const next = await getPipelineSummary(environmentId, signal);
        if (!signal.aborted) setResult(next);
      } else {
        const options = (await listEnvironments(signal)).filter(item => item.status === 'ACTIVE');
        if (!signal.aborted) {
          setEnvironments(options);
          setEnvironmentId(options[0]?.environment_id);
        }
      }
    }

    async function poll() {
      if (disposed || document.hidden || request) return;
      const controller = new AbortController();
      request = controller;
      try {
        // A previous environment's aborted fetch may still be settling.
        await pending.current?.catch(() => {});
        if (controller.signal.aborted) return;
        const work = load(controller.signal);
        pending.current = work;
        try {
          await work;
        } finally {
          if (pending.current === work) pending.current = null;
        }
        if (!controller.signal.aborted) setError(false);
      } catch {
        if (!controller.signal.aborted) setError(true);
      } finally {
        request = undefined;
        if (!disposed && !document.hidden) {
          if (controller.signal.aborted) void poll();
          else timer = window.setTimeout(() => void poll(), intervalMs);
        }
      }
    }

    function visibilityChanged() {
      window.clearTimeout(timer);
      if (document.hidden) request?.abort();
      else void poll();
    }

    document.addEventListener('visibilitychange', visibilityChanged);
    void poll();
    return () => {
      disposed = true;
      window.clearTimeout(timer);
      request?.abort();
      document.removeEventListener('visibilitychange', visibilityChanged);
    };
  }, [environmentId]);

  const loading = !error && (environments === null || Boolean(environmentId && !data));
  return (
    <section className="pipeline" aria-labelledby="pipeline-title" aria-busy={loading}>
      <div className="pipeline-heading">
        <div>
          <h1 id="pipeline-title">Data Pipeline</h1>
          <label className="pipeline-picker">
            <span>Environment</span>
            <Select aria-label="Environment" value={environmentId} disabled={!environments?.length}
              options={(environments ?? []).map(item => ({ value: item.environment_id, label: item.name }))}
              onChange={id => { setResult(undefined); setError(false); setEnvironmentId(id); }}
              placeholder="Chọn môi trường"
            />
          </label>
        </div>
        <span className="pipeline-muted">Cập nhật gần nhất {data ? formatTime(data.generated_at) : '—'}</span>
      </div>
      {loading && <Card><Skeleton active aria-label="Đang tải số liệu Pipeline" /></Card>}
      {error && (
        <Alert type={data ? 'warning' : 'error'} showIcon
          title={data ? 'Cập nhật thất bại. Số liệu đang hiển thị có thể đã cũ.' : 'Không thể tải số liệu Pipeline.'}
          description="Trang sẽ tự thử lại khi đang mở." />
      )}
      {environments?.length === 0 && !error && <Empty description="Không có môi trường đang hoạt động." />}
      {data && <PipelineContent data={data} />}
    </section>
  );
}
