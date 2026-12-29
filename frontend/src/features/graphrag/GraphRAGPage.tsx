import { TurnContext } from './components/TurnContext';
import { Checkbox } from 'antd';
import type { EvidenceTransfer } from './components/ImportEvidence';
import { Alert, Button, Skeleton } from 'antd';
import { Copy, SquarePen } from 'lucide-react';
import { useEffect, useRef, useState } from 'react';
import { EvidenceWorkspace } from './components/EvidenceWorkspace';
import { QuestionComposer } from './components/QuestionComposer';
import { ResponsePanel } from './components/ResponsePanel';
import { useGraphRAG } from './hooks/useGraphRAG';
import type { EvidenceRef, Mode } from './types/graphragTypes';
import './graphrag.css';

export default function GraphRAGPage({ model, transfer }: { model: ReturnType<typeof useGraphRAG>;
  transfer: (request: EvidenceTransfer) => void }) {
  const [mode, setMode] = useState<Mode>('QUERY');
  const [question, setQuestion] = useState('');
  const [picked, setPicked] = useState<{ turnId: number; ref: EvidenceRef } | null>(null);
  const thread = useRef<HTMLDivElement>(null);
  const { workspace, turns } = model;
  const empty = !turns.length;
  const pickedResult = turns.find(turn => turn.id === picked?.turnId)?.result;
  const environment = workspace?.environments.find(row => row.id === pickedResult?.context?.environment_id);

  // Đưa câu hỏi mới nhất lên đầu khung chat.
  useEffect(() => {
    const box = thread.current;
    const last = box?.lastElementChild;
    if (box && last instanceof HTMLElement) box.scrollTop = last.offsetTop;
  }, [turns.length]);

  return <section className="rag-page" data-empty={empty} aria-labelledby="rag-title">
    <header className="rag-topbar">
      <h1 id="rag-title">GraphRAG</h1>
      {!empty && <Button type="text" icon={<SquarePen size={16} />}
        onClick={() => { model.reset(); setPicked(null); setQuestion(''); }}>Cuộc trò chuyện mới</Button>}
    </header>

    <div className="rag-thread" ref={thread} aria-live="polite">
      {turns.map(turn => <div className="rag-column rag-turn" key={turn.id}>
        <p className="rag-question">{turn.question}</p>
        <TurnContext turn={turn} environment={workspace?.environments.find(e => e.id === turn.result?.context?.environment_id)} />
        <div className="rag-reply">
          {turn.result ? <>
            <ResponsePanel result={turn.result} select={ref => setPicked({ turnId: turn.id, ref })} />
            {turn.result.response?.answer && <Button type="text" size="small" aria-label="Sao chép câu trả lời"
              title="Sao chép câu trả lời" icon={<Copy size={15} />}
              onClick={() => void navigator.clipboard?.writeText(turn.result?.response?.answer ?? '')} />}
          </> : turn.error ? <Alert type="error" showIcon title={turn.error} />
            : turn.stopped ? <span className="rag-muted">Đã dừng tạo câu trả lời.</span>
              : <span className="rag-thinking" role="status">Đang truy xuất bằng chứng…</span>}
        </div>
      </div>)}
    </div>

    <div className="rag-column rag-dock">
      {empty && <p className="rag-welcome">Bạn muốn điều tra gì hôm nay?</p>}
      {!workspace && (model.loadError ?
        <Alert type="error" showIcon title={model.loadError}
          action={<Button size="small" onClick={model.retry}>Thử lại</Button>} /> :
        <Skeleton active paragraph={false} aria-label="Đang tải GraphRAG" />)}
      {model.unavailable && <Alert type="warning" showIcon title={model.unavailable} />}
      <Checkbox checked={model.approved} onChange={e => model.setApproved(e.target.checked)}>
        Cho phép gửi câu hỏi và ngữ cảnh đã chọn tới {workspace?.provider.name ?? 'provider Cloud'}
      </Checkbox>
      <QuestionComposer question={question} onChange={setQuestion} mode={mode} onModeChange={setMode}
        busy={model.busy} allowed={model.ready} stop={model.stop}
        submit={() => {
          void model.submit(question, mode);
          setQuestion('');
        }} />
      <p className="rag-hint">Mỗi câu hỏi được xử lý độc lập. Hãy kiểm tra bằng chứng trước khi kết luận.</p>
    </div>

    {pickedResult && picked && environment && <EvidenceWorkspace key={picked.turnId} result={pickedResult}
      environment={environment} picked={picked.ref} select={ref => setPicked({ turnId: picked.turnId, ref })}
      transfer={request => { setPicked(null); transfer(request); }} close={() => setPicked(null)} />}
  </section>;
}
