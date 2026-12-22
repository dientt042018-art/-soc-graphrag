import { useEffect, useRef, useState } from 'react';
import { ApiError } from '../../../shared/api/client';
import { fetchWorkspace, runQuestion } from '../api/graphragApi';
import type { Filters, Mode, WorkspaceContext, WorkspaceResult } from '../types/graphragTypes';

const messages: Record<string, string> = {
  CLOUD_APPROVAL_REQUIRED: 'Cloud đang tắt ở máy chủ hoặc chưa được đồng ý cho lượt này.',
  SOURCE_NOT_AVAILABLE: 'Nguồn không thuộc phạm vi truy cập hiện tại.',
  SCOPE_NOT_AVAILABLE: 'Scope không thuộc các nguồn đã chọn.',
  SELECT_ENVIRONMENT: 'Chọn một môi trường được xác minh.',
  GEMINI_NOT_CONFIGURED: 'Gemini chưa được cấu hình ở máy chủ.',
  RUNTIME_UNAVAILABLE_OR_INCOMPATIBLE: 'Runtime GraphRAG chưa khả dụng hoặc chưa khớp target.',
};

function describe(error: unknown) {
  const detail = error instanceof ApiError && error.body && typeof error.body === 'object' && 'detail' in error.body ?
    error.body.detail : null;
  return typeof detail === 'string' ? messages[detail] ?? detail : 'Không thể hoàn tất yêu cầu GraphRAG.';
}

export function useGraphRAG() {
  const [workspace, setWorkspace] = useState<WorkspaceContext | null>(null);
  const [loadError, setLoadError] = useState('');
  const [revision, setRevision] = useState(0);
  const [result, setResult] = useState<WorkspaceResult | null>(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const active = useRef<AbortController | null>(null);
  useEffect(() => {
    const controller = new AbortController();
    fetchWorkspace(controller.signal).then(data => { if (!controller.signal.aborted) setWorkspace(data); })
      .catch(err => { if (!controller.signal.aborted) setLoadError(describe(err)); });
    return () => controller.abort();
  }, [revision]);
  useEffect(() => () => active.current?.abort(), []);

  async function submit(question: string, mode: Mode, environment: string, filters: Filters, approved: boolean) {
    if (active.current || !question.trim() || !approved || !workspace?.provider.cloud_allowed) return;
    const controller = new AbortController();
    active.current = controller;
    setError('');
    setBusy(true);
    setResult(null);
    try {
      const data = await runQuestion({ ...filters, question, mode, environment_id: environment,
        cloud_approved: approved }, controller.signal);
      if (!controller.signal.aborted) {
        if (data.contract_version !== 'soc.graphrag.workspace.v2' || (data.context &&
            (data.context.environment_id !== environment || data.context.graph_target_id !== workspace.target_id))) {
          throw new Error('Workspace context changed');
        }
        setResult(data);
      }
    } catch (err) {
      if (!controller.signal.aborted) setError(describe(err));
    } finally {
      active.current = null;
      if (!controller.signal.aborted) setBusy(false);
    }
  }

  return { workspace, loadError, retry: () => { setLoadError(''); setRevision(value => value + 1); },
    result, error, busy, submit };
}
