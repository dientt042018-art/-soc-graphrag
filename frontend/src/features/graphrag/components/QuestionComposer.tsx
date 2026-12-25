import { Button, Input, Segmented } from 'antd';
import { ArrowUp, Square } from 'lucide-react';
import type { Mode } from '../types/graphragTypes';

export function QuestionComposer({ question, onChange, mode, onModeChange, busy, allowed, submit, stop }: {
  question: string; onChange: (value: string) => void; mode: Mode; onModeChange: (value: Mode) => void;
  busy: boolean; allowed: boolean; submit: () => void; stop: () => void;
}) {
  const send = () => { if (allowed && !busy && question.trim()) submit(); };
  return <form className="rag-composer" onSubmit={event => { event.preventDefault(); send(); }}>
    <Input.TextArea aria-label="Câu hỏi" variant="borderless" value={question}
      onChange={event => onChange(event.target.value)} placeholder="Hỏi về dữ liệu SOC…"
      maxLength={4000} autoSize={{ minRows: 1, maxRows: 8 }}
      onKeyDown={event => {
        // isComposing: không gửi khi bộ gõ (IME) đang ghép chữ.
        if (event.key !== 'Enter' || event.shiftKey || event.nativeEvent.isComposing) return;
        event.preventDefault();
        send();
      }} />
    <div className="rag-composer-bar">
      <Segmented<Mode> aria-label="Chế độ GraphRAG" shape="round" value={mode} onChange={onModeChange} disabled={busy}
        options={[{ label: 'Query', value: 'QUERY' }, { label: 'Investigation', value: 'INVESTIGATION' }]} />
      {busy
        ? <Button key="stop" shape="circle" type="primary" aria-label="Dừng"
            icon={<Square size={13} fill="currentColor" />} onClick={event => { event.preventDefault(); stop(); }} />
        : <Button key="send" shape="circle" type="primary" htmlType="submit" aria-label="Gửi"
            icon={<ArrowUp size={18} />} disabled={!allowed || !question.trim()} />}
    </div>
  </form>;
}
