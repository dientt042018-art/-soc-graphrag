import { StrictMode, useEffect, useState } from 'react';
import { createRoot } from 'react-dom/client';
import './style.css';

type Status = 'checking' | 'available' | 'unavailable' | 'unknown';
type DependencyStatus = 'available' | 'unavailable';
type Services = { api: Status; sqlite: Status; neo4j: Status };

const pending: Services = { api: 'checking', sqlite: 'checking', neo4j: 'checking' };
const disconnected: Services = { api: 'unavailable', sqlite: 'unknown', neo4j: 'unknown' };
const labels: Record<Status, string> = {
  checking: 'Checking', available: 'Available', unavailable: 'Unavailable', unknown: 'Unknown',
};

function isDependencyStatus(value: unknown): value is DependencyStatus {
  return value === 'available' || value === 'unavailable';
}

async function readReadiness(signal: AbortSignal): Promise<Pick<Services, 'sqlite' | 'neo4j'>> {
  const response = await fetch('/api/v1/health/ready', { signal, cache: 'no-store' });
  if (!response.ok && response.status !== 503) throw new Error('Unexpected readiness response');
  const payload = await response.json();
  const sqlite = payload?.dependencies?.sqlite;
  const neo4j = payload?.dependencies?.neo4j;
  if (!isDependencyStatus(sqlite) || !isDependencyStatus(neo4j)) {
    throw new Error('Missing dependency status');
  }
  return { sqlite, neo4j };
}

async function readLiveness(signal: AbortSignal): Promise<boolean> {
  const response = await fetch('/api/v1/health/live', { signal, cache: 'no-store' });
  return response.ok && (await response.json())?.status === 'alive';
}

function SystemStatus() {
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
  let message = 'Checking the API and its dependencies…';
  if (!checking) {
    if (services.api === 'unavailable') message = 'Cannot reach the backend API.';
    else if (services.sqlite === 'unknown') message = 'Could not read dependency status.';
    else if (services.sqlite === 'unavailable' || services.neo4j === 'unavailable') {
      message = 'One or more dependencies are unavailable.';
    } else message = 'All services are available.';
  }

  return (
    <main className="shell">
      <header className="brand">
        <span className="brand-mark" aria-hidden="true" />
        SOC GraphRAG
      </header>
      <section aria-labelledby="status-title">
        <div className="heading">
          <h1 id="status-title">System Status</h1>
          <button disabled={checking} onClick={() => {
            setServices(pending);
            setAttempt((previous) => previous + 1);
          }}>
            Check again
          </button>
        </div>
        <p className="message" role="status">{message}</p>
        <dl className="services" aria-busy={checking}>
          <Service name="Backend API" status={services.api} />
          <Service name="SQLite" status={services.sqlite} />
          <Service name="Neo4j" status={services.neo4j} />
        </dl>
      </section>
    </main>
  );
}

function Service({ name, status }: { name: string; status: Status }) {
  return (
    <div className="service">
      <dt>{name}</dt>
      <dd className={`status ${status}`}><span aria-hidden="true" />{labels[status]}</dd>
    </div>
  );
}

createRoot(document.getElementById('root')!).render(<StrictMode><SystemStatus /></StrictMode>);
