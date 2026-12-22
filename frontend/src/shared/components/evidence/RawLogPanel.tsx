import { Alert, Button, Descriptions, Empty, Select, Tag } from 'antd';
import { Copy, FileText, WrapText } from 'lucide-react';
import { useState } from 'react';
import type { RawEvidence, RawReference } from '../../api/explorer.api';

function decodeText(raw: RawEvidence) {
  if (raw.payload_encoding !== 'base64') return null;
  try {
    const bytes = Uint8Array.from(atob(raw.payload), character => character.charCodeAt(0));
    if (bytes.length !== raw.payload_size_bytes) return null;
    const text = new TextDecoder('utf-8', { fatal: true, ignoreBOM: true }).decode(bytes);
    const binaryControls = Array.from(text).some(character => {
      const code = character.codePointAt(0) ?? 0;
      return (code < 32 && code !== 9 && code !== 10 && code !== 13) || code === 127;
    });
    return binaryControls ? null : text;
  } catch {
    return null;
  }
}

function RawText({ text }: { text: string }) {
  const [wrap, setWrap] = useState(true);
  const [message, setMessage] = useState('');
  return <>
    <div className="evidence-actions">
      <Button size="small" icon={<WrapText size={14} />} aria-pressed={wrap}
        onClick={() => setWrap(value => !value)}>{wrap ? 'Tắt xuống dòng' : 'Bật xuống dòng'}</Button>
      <Button size="small" icon={<Copy size={14} />} onClick={async () => {
        try {
          await navigator.clipboard.writeText(text);
          setMessage('Đã sao chép raw log.');
        } catch {
          setMessage('Không thể truy cập clipboard.');
        }
      }}>Sao chép raw log</Button>
    </div>
    {message && <p className="evidence-muted" role="status">{message}</p>}
    <pre className={wrap ? 'evidence-json' : 'evidence-json evidence-unwrapped'}
      tabIndex={0} aria-label="Raw log">{text}</pre>
  </>;
}

export function RawLogPanel({ references, ordinal, select, load, loading, raw, error }: {
  references: RawReference[]; ordinal: number | undefined; select: (ordinal: number) => void;
  load: () => void; loading: boolean; raw: RawEvidence | null; error: string;
}) {
  if (references.length === 0) return <Empty description="Không có raw reference trong kết quả." />;
  const selected = references.find(ref => ref.ordinal === ordinal);
  const text = raw && decodeText(raw);
  return <section className="evidence-surface">
    <div className="evidence-toolbar">
      <h3>Raw Reference</h3><span className="evidence-muted">{references.length} reference</span>
    </div>
    <div className="evidence-actions">
      <Select aria-label="Raw reference" value={ordinal} virtual={false}
        options={references.map(ref => ({ value: ref.ordinal, label: `Ordinal ${ref.ordinal}` }))}
        onChange={select} />
      <Button type="primary" disabled={!selected} loading={loading} onClick={load}>Tải raw log</Button>
    </div>
    {!raw && !error && <div className="evidence-empty" role="status"><FileText size={16} aria-hidden />
      {loading ? 'Đang tải raw log…' : 'Nội dung raw log được tải theo yêu cầu.'}
    </div>}
    {error && <Alert type="error" showIcon title={error} />}
    {raw && (text === null ? (
      <Alert type="info" showIcon title="Payload nhị phân hoặc không phải văn bản UTF-8 hợp lệ."
        description="Payload được giữ ở dạng Base64." />
    ) : <RawText key={raw.raw_record_id} text={text ?? ''} />)}
    {selected && <details className="evidence-details">
      <summary>Chi tiết kỹ thuật <Tag>Ordinal {selected.ordinal}</Tag></summary>
      <Descriptions column={1} size="small" items={[
        { key: 'id', label: 'Raw record ID', children: <code>{selected.raw_record_id}</code> },
        { key: 'sha', label: 'SHA-256', children: <code>{selected.payload_sha256}</code> },
        ...(raw ? [
          { key: 'type', label: 'Content type', children: raw.content_type },
          { key: 'time', label: 'Thời gian tiếp nhận', children: raw.received_at },
        ] : []),
      ]} />
    </details>}
  </section>;
}
