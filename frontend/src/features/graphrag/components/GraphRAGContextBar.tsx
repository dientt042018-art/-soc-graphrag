import { Card, Segmented, Select, Tag } from 'antd';
import type { ReactNode } from 'react';
import type { Mode, WorkspaceContext } from '../types/graphragTypes';

export function GraphRAGContextBar({ workspace, environment, selectEnvironment, mode, selectMode, busy, filters, advanced }: {
  workspace: WorkspaceContext; environment: string; selectEnvironment: (id: string) => void;
  mode: Mode; selectMode: (mode: Mode) => void; busy: boolean; filters: ReactNode; advanced: boolean;
}) {
  return <Card size="small">
    <div className="rag-context">
      <label>Môi trường<Select aria-label="Môi trường" value={environment || undefined} disabled={busy}
        options={workspace.environments.map(entry => ({ label: entry.name, value: entry.id }))} onChange={selectEnvironment} /></label>
      <Segmented<Mode> aria-label="Chế độ GraphRAG" value={mode} disabled={busy} onChange={selectMode}
        options={workspace.modes.map(value => ({ value, label: value === 'QUERY' ? 'Query' : 'Investigation' }))} />
      <Tag color={workspace.provider.configured && workspace.provider.cloud_allowed ? 'green' : 'default'}>
        {workspace.provider.name} · {workspace.provider.configured ? 'đã cấu hình' : 'chưa cấu hình'} · Cloud {workspace.provider.cloud_allowed ? 'được phép' : 'tắt'}
      </Tag>
    </div>
    {mode === 'QUERY' && <p className="rag-muted">Query truy xuất bằng chứng. Chọn Investigation khi cần chạy Playbook.</p>}
    <details className="rag-advanced"><summary>Advanced Filters{advanced ? ' · đã áp dụng' : ''}</summary>{filters}</details>
  </Card>;
}
