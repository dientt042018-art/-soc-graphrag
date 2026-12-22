import { Button } from 'antd';
import { useEffect, useState } from 'react';
import { ApiError, requestJson } from '../../shared/api/client';

type Status = 'checking' | 'available' | 'unavailable' | 'unknown';
type DependencyStatus = 'available' | 'unavailable';
type Services = { api: Status; sqlite: Status; neo4j: Status };
type Readiness = { dependencies?: { sqlite?: unknown; neo4j?: unknown } };

const pending: Services = { api: 'checking', sqlite: 'checking', neo4j: 'checking' };
const disconnected: Services = { api: 'unavailable', sqlite: 'unknown', neo4j: 'unknown' };
const labels: Record<Status, string> = {
  checking: 'Đang kiểm tra', available: 'Khả dụng', unavailable: 'Không khả dụng', unknown: 'Chưa xác định',
};

function isDependencyStatus(value: unknown): value is DependencyStatus {
  return value === 'available' || value === 'unavailable';
}

async function readReadiness(signal: AbortSignal): Promise<Pick<Services, 'sqlite' | 'neo4j'>> {
  let payload: Readiness;
  try {
    payload = await requestJson<Readiness>('/api/v1/health/ready', { signal, cache: 'no-store' });
  } catch (error) {
    if (!(error instanceof ApiError) || error.status !== 503) throw error;
    payload = error.body as Readiness;
  }
  const { sqlite, neo4j } = payload?.dependencies ?? {};
  if (!isDependencyStatus(sqlite) || !isDependencyStatus(neo4j)) {
    throw new Error('Missing dependency status');
  }
  return { sqlite, neo4j };
}

async function readLiveness(signal: AbortSignal): Promise<boolean> {
  const payload = await requestJson<{ status?: unknown }>('/api/v1/health/live', { signal, cache: 'no-store' });
  return payload?.status === 'alive';
}

export function SystemStatusPage() {
  const [attempt, setAttempt] = useState(0);
  const [services, setServices] = useState<Services>(pending);

  useEffect(() => {
    const controller = new AbortController();
    const signal = AbortSignal.any([controller.signal, AbortSignal.timeout(10_000)]);

    void Promise.allSettled([readLiveness(signal), readReadiness(signal)]).then(([live, ready]) => {
      if (controller.signal.aborted) return;
      if (live.status !== 'fulfilled' || !live.value) {
        setServices(disconnected);
      } else {
        const dependencies = ready.status === 'fulfilled' ? ready.value : disconnected;
        setServices({ sqlite: dependencies.sqlite, neo4j: dependencies.neo4j, api: 'available' });
      }
    });

    return () => controller.abort();
  }, [attempt]);

  const checking = services.api === 'checking';
  let message = 'Đang kiểm tra API và các dịch vụ phụ thuộc…';
  if (!checking) {
    if (services.api === 'unavailable') message = 'Không thể kết nối backend API.';
    else if (services.sqlite === 'unknown') message = 'Không đọc được trạng thái dịch vụ phụ thuộc.';
    else if (services.sqlite === 'unavailable' || services.neo4j === 'unavailable') {
      message = 'Có dịch vụ phụ thuộc không khả dụng.';
    } else message = 'Tất cả dịch vụ đều khả dụng.';
  }

  return (
    <section className="system-status" aria-labelledby="status-title">
      <div className="status-heading">
        <h1 id="status-title">Trạng thái hệ thống</h1>
        <Button loading={checking} onClick={() => {
          setServices(pending);
          setAttempt(previous => previous + 1);
        }}>Kiểm tra lại</Button>
      </div>
      <p className="status-message" role="status">{message}</p>
      <dl className="status-list" aria-busy={checking}>
        <Service name="Backend API" status={services.api} />
        <Service name="SQLite" status={services.sqlite} />
        <Service name="Neo4j" status={services.neo4j} />
      </dl>
    </section>
  );
}

function Service({ name, status }: { name: string; status: Status }) {
  return (
    <div className="status-row">
      <dt>{name}</dt>
      <dd className={`service-state ${status}`}>{labels[status]}</dd>
    </div>
  );
}

