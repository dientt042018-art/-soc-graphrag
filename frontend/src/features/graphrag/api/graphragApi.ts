import { requestJson } from '../../../shared/api/client';
import type { Filters, Mode, WorkspaceContext, WorkspaceResult } from '../types/graphragTypes';

export const fetchWorkspace = (signal: AbortSignal) =>
  requestJson<WorkspaceContext>('/api/v1/graphrag/context', { signal, cache: 'no-store', sameOrigin: true });

export const runQuestion = (body: Filters & { question: string; mode: Mode; environment_id: string; cloud_approved: boolean },
  signal: AbortSignal) => {
  const experimental = new URLSearchParams(window.location.search).get('graphrag');
  return requestJson<WorkspaceResult>('/api/v1/graphrag/query', {
    method: 'POST', body: { ...body, ...(['initial', 'supplementary'].includes(experimental ?? '') ? { experimental } : {}) }, signal, cache: 'no-store', sameOrigin: true,
  });
};
