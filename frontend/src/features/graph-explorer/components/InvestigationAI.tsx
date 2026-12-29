import { TurnContext } from '../../graphrag/components/TurnContext';
import { Alert, Button, Checkbox, Select, Space } from 'antd';
import { useState } from 'react';
import { EvidenceWorkspace } from '../../graphrag/components/EvidenceWorkspace';
import type { EvidenceTransfer } from '../../graphrag/components/ImportEvidence';
import { QuestionComposer } from '../../graphrag/components/QuestionComposer';
import { ResponsePanel } from '../../graphrag/components/ResponsePanel';
import type { useGraphRAG } from '../../graphrag/hooks/useGraphRAG';
import type { EvidenceRef, Mode, Seed } from '../../graphrag/types/graphragTypes';
import type { ExplorerContext } from '../../../shared/api/explorer.api';

export function InvestigationAI({ chat, context, initial, scene, range, transfer, openWorkspace, close, enabled }: {
  chat: ReturnType<typeof useGraphRAG>; context: ExplorerContext; initial: (Seed & { label: string })[];
  scene: number; range?: number[]; transfer: (request: EvidenceTransfer) => void;
  openWorkspace: () => void; close: () => void; enabled: boolean;
}) {
  const [selected, setSelected] = useState(initial);
  const [question, setQuestion] = useState('');
  const [mode, setMode] = useState<Mode>('QUERY');
  const [sourceIds, setSources] = useState<string[]>([]);
  const [scope, setScope] = useState<string>();
  const [useTime, setUseTime] = useState(Boolean(range));
  const [picked, pick] = useState<{ id: number; ref: EvidenceRef }>();
  const env = chat.workspace?.target_id === context.target_id ?
    chat.workspace.environments.find(e => e.id === context.environment_id) : undefined;
  const scopes = [...new Set(env?.sources.filter(s => !sourceIds.length || sourceIds.includes(s.id))
    .flatMap(s => s.scopes))];
  const turns = chat.turns.filter(t => t.submission.scene === scene);
  const result = turns.find(t => t.id === picked?.id)?.result;
  return <div className="kg-panel-body">
    <Space wrap><Button onClick={close}>Chi tiết</Button><Button onClick={openWorkspace}>Mở trong GraphRAG</Button></Space>
    <p>{context.environment_name} · {selected.length} điểm bắt đầu</p>
    <Space wrap>{selected.map(seed => <Button size="small" className="kg-ai-seed" key={seed.id} onClick={() =>
      setSelected(rows => rows.filter(row => row.id !== seed.id))}>{seed.label} ×</Button>)}</Space>
    {selected.length > 8 && <Alert type="warning" title="Bỏ bớt điểm bắt đầu để còn tối đa 8." />}
    <p>Mỗi câu hỏi độc lập. Điểm bắt đầu giúp định hướng truy xuất theo phạm vi đã chọn.</p>
    <Select mode="multiple" aria-label="Nguồn AI" placeholder="Mọi nguồn Workspace hiện hoạt"
      style={{ width:'100%' }} value={sourceIds} onChange={value => { setSources(value); setScope(undefined); }}
      options={env?.sources.map(s => ({ label:s.name, value:s.id }))} />
    <Select allowClear aria-label="Scope AI" placeholder="Scope của các nguồn đã chọn" style={{ width:'100%' }}
      value={scope} onChange={setScope} options={scopes.map(value => ({
        label:context.scopes.find(s => s.token === value)?.label ?? value, value,
      }))} />
    {!!range && <Checkbox checked={useTime} onChange={e => setUseTime(e.target.checked)}>Dùng khoảng Timeline đã chọn</Checkbox>}
    <p>{useTime && range ? range.map(ms => new Date(ms).toISOString()).join(' → ') : 'Thời gian theo mặc định Workspace'}</p>
    {!env && <Alert type="warning" title={chat.loadError || 'Workspace chưa sẵn sàng hoặc target không khớp.'} />}
    {chat.unavailable && <Alert type="warning" title={chat.unavailable} />}
    <Checkbox checked={chat.approved} onChange={e => chat.setApproved(e.target.checked)}>
      Cho phép gửi câu hỏi và ngữ cảnh đã chọn tới {chat.workspace?.provider.name ?? 'provider Cloud'}
    </Checkbox>
    <QuestionComposer question={question} onChange={setQuestion} mode={mode} onModeChange={setMode}
      busy={chat.busy} stop={chat.stop} allowed={enabled && Boolean(env && chat.ready && selected.length <= 8)} submit={() => {
        if (!env) return;
        void chat.submit(question, mode, { environment: env.id, scene,
          selected: selected.map(({kind,id,projection_fingerprint}) => ({kind,id,projection_fingerprint})),
          filters: {source_ids:sourceIds,scope,time: useTime && range ?
            {start_ms:range[0],end_ms:range[1]! - 1} : undefined} });
        setQuestion('');
      }} />
    {turns.map(t => <div key={t.id}>
      <p>{t.question}</p>
      <TurnContext turn={t} environment={env} labels={context.scopes} />
      {t.result ? <ResponsePanel result={t.result} select={ref => pick({id:t.id,ref})} /> :
        <p>{t.error || (t.stopped ? 'Đã dừng chờ phản hồi.' : 'Đang truy xuất…')}</p>}
    </div>)}
    {picked && result && env && <EvidenceWorkspace key={picked.id} result={result} environment={env}
      picked={picked.ref} select={ref => pick({...picked,ref})} close={() => pick(undefined)}
      transfer={request => { pick(undefined); transfer(request); }} />}
  </div>;
}
