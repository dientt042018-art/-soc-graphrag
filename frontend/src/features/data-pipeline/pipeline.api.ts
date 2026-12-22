import { requestJson } from '../../shared/api/client';
import type { PipelineSummary } from './pipeline.types';

export function getPipelineSummary(environmentId: string, signal: AbortSignal) {
  const query = new URLSearchParams({ environment_id: environmentId });
  return requestJson<PipelineSummary>(`/api/v1/pipeline/summary?${query}`, {
    signal, sameOrigin: true, cache: 'no-store',
  });
}
