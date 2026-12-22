import { requestJson } from '../../../shared/api/client';
import type { Filters, Mode, WorkspaceContext, WorkspaceResult } from '../types/graphragTypes';

export const fetchWorkspace = (signal: AbortSignal) =>
  requestJson<WorkspaceContext>('/api/v1/graphrag/context', { signal, cache: 'no-store', sameOrigin: true });

export const runQuestion = (body: Filters & { question: string; mode: Mode; environment_id: string; cloud_approved: boolean },
  signal: AbortSignal) => requestJson<WorkspaceResult>('/api/v1/graphrag/query', {
    method: 'POST', body, signal, cache: 'no-store', sameOrigin: true,
  });
