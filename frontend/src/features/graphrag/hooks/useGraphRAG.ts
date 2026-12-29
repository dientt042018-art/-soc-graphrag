import { useEffect, useRef, useState } from 'react';
import { ApiError } from '../../../shared/api/client';
import { getExplorerContext } from '../../../shared/api/explorer.api';
import { fetchWorkspace, runQuestion } from '../api/graphragApi';
import type { Filters, Mode, Seed, WorkspaceContext, WorkspaceResult } from '../types/graphragTypes';

const messages: Record<string, string> = {
  CLOUD_APPROVAL_REQUIRED: 'Máy chủ không cho phép gửi yêu cầu lên Cloud.',
  GRAPH_TARGET_CHANGED: 'Target Workspace đã thay đổi. Hãy tải lại ngữ cảnh.',
  SOURCE_NOT_AVAILABLE: 'Nguồn không thuộc phạm vi truy cập hiện tại.',
  SCOPE_NOT_AVAILABLE: 'Scope không thuộc các nguồn đã chọn.',
  SELECT_ENVIRONMENT: 'Không xác định được môi trường GraphRAG đang hoạt động.',
  DEEPSEEK_NOT_CONFIGURED: 'DeepSeek chưa được cấu hình ở máy chủ.',
  RUNTIME_UNAVAILABLE_OR_INCOMPATIBLE: 'Runtime GraphRAG chưa khả dụng hoặc chưa khớp target.',
};

function describe(error: unknown) {
  const detail = error instanceof ApiError && error.body && typeof error.body === 'object' && 'detail' in error.body ?
    error.body.detail : null;
  return typeof detail === 'string' ? messages[detail] ?? detail : 'Không thể hoàn tất yêu cầu GraphRAG.';
}

export type Submission = { environment?: string; filters?: Filters; selected?: Seed[]; scene?: number };
export type Turn = { id: number; question: string; mode: Mode; submission: Submission; result?: WorkspaceResult; error?: string; stopped?: boolean };

export function useGraphRAG() {
  const [workspace, setWorkspace] = useState<WorkspaceContext | null>(null);
  const [environmentId, setEnvironmentId] = useState<string>();
  const [loadError, setLoadError] = useState('');
  const [revision, setRevision] = useState(0);
  const [turns, setTurns] = useState<Turn[]>([]);
  const nextId = useRef(0);
  const [approved, setApproved] = useState(false);
  const [busy, setBusy] = useState(false);
  const active = useRef<AbortController | null>(null);
  useEffect(() => {
    const controller = new AbortController();
    fetchWorkspace(controller.signal).then(async data => {
      const current = data.environments.length > 1 ? await getExplorerContext(controller.signal) : null;
      const environment = current
        ? data.environments.find(row => current.target_id === data.target_id && row.id === current.environment_id)
        : data.environments[0];
      if (!controller.signal.aborted) {
        setWorkspace(data);
        setEnvironmentId(environment?.id);
      }
    })
      .catch(err => { if (!controller.signal.aborted) setLoadError(describe(err)); });
    return () => controller.abort();
  }, [revision]);
  useEffect(() => () => active.current?.abort(), []);

  const unavailable = workspace && (!environmentId ? messages.SELECT_ENVIRONMENT
    : !workspace.provider.cloud_allowed ? messages.CLOUD_APPROVAL_REQUIRED
    : !workspace.provider.configured ? messages.DEEPSEEK_NOT_CONFIGURED : '');
  const patch = (id: number, change: Partial<Turn>) =>
    setTurns(rows => rows.map(row => row.id === id ? { ...row, ...change } : row));

  async function submit(question: string, mode: Mode, submission: Submission = {}) {
    const environment = submission.environment ?? environmentId;
    if (active.current || !question.trim() || !workspace || !environment || unavailable || !approved || (submission.selected?.length ?? 0) > 8) return;
    const controller = new AbortController();
    active.current = controller;
    const id = ++nextId.current;
    setTurns(rows => [...rows.slice(-19), { id, question, mode, submission }]);
    setBusy(true);
    try {
      const data = await runQuestion({ source_ids: [], ...submission.filters, selected_objects: submission.selected,
        question, mode, environment_id: environment, expected_target_id: workspace.target_id, cloud_approved: approved }, controller.signal);
      if (!controller.signal.aborted) {
        if (data.contract_version !== 'soc.graphrag.workspace.v2' || (data.context &&
            (data.context.environment_id !== environment || data.context.graph_target_id !== workspace.target_id))) {
          throw new Error('Workspace context changed');
        }
        patch(id, { result: data });
      }
    } catch (err) {
      if (!controller.signal.aborted) patch(id, { error: describe(err) });
    } finally {
      // Lượt đã bị dừng không được ghi đè trạng thái của lượt mới.
      if (active.current === controller) {
        active.current = null;
        setBusy(false);
      }
    }
  }

  function stop() {
    if (!active.current) return;
    active.current.abort();
    active.current = null;
    setBusy(false);
    patch(nextId.current, { stopped: true });
  }

  function reset() {
    stop();
    setTurns([]);
  }

  return { workspace, loadError, retry: () => { setLoadError(''); setRevision(value => value + 1); },
    approved, setApproved, turns, busy, submit, stop, reset, unavailable, ready: Boolean(workspace && environmentId && !unavailable && approved) };
}
