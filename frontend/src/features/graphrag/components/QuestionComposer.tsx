import { Button, Checkbox, Input } from 'antd';
import { Send } from 'lucide-react';

export function QuestionComposer({ question, onChange, busy, allowed, approved, setApproved, submit }: {
  question: string; onChange: (value: string) => void; busy: boolean; allowed: boolean; approved: boolean;
  setApproved: (value: boolean) => void; submit: () => void;
}) {
  return <form className="rag-composer" onSubmit={event => {
    event.preventDefault();
    if (allowed && approved && !busy && question.trim()) submit();
  }}>
    <label htmlFor="rag-question">Câu hỏi</label>
    <Input.TextArea id="rag-question" value={question} onChange={event => onChange(event.target.value)}
      placeholder="Nhập câu hỏi về dữ liệu SOC…" maxLength={4000} autoSize={{ minRows: 3, maxRows: 8 }} disabled={busy} />
    <Checkbox checked={approved} disabled={busy || !allowed} onChange={event => setApproved(event.target.checked)}>
      Đồng ý gửi câu hỏi và bằng chứng đã giảm trường lên Gemini cho lượt này.
    </Checkbox>
    <Button htmlType="submit" type="primary" icon={<Send size={15} />}
      loading={busy} disabled={!allowed || !approved || !question.trim()}>Gửi yêu cầu</Button>
  </form>;
}
