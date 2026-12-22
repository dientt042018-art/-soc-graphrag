import { requestJson } from '../../shared/api/client';
import type { DashboardFilter, DashboardSummary, Environment } from './dashboard.types';

export function getEnvironments(signal: AbortSignal) {
  return requestJson<Environment[]>('/api/v1/environments', { signal, cache: 'no-store' });
}

export function getSummary(filter: DashboardFilter, signal: AbortSignal) {
  const query = new URLSearchParams({ environment_id: filter.environmentId });
  if (filter.startMs !== undefined) query.set('start_ms', String(filter.startMs));
  if (filter.endMs !== undefined) query.set('end_ms', String(filter.endMs));
  return requestJson<DashboardSummary>(`/api/v1/dashboard/summary?${query}`, { signal, cache: 'no-store' });
}
