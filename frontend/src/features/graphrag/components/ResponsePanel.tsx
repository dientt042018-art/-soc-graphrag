import { Alert, Tag } from 'antd';
import type { ReactNode } from 'react';
import type { EvidenceRef, WorkspaceResult } from '../types/graphragTypes';
import { HypothesisAssessment } from './HypothesisAssessment';

const statuses: Record<string, string> = {
  COMPLETE: 'Hoàn tất', PARTIAL: 'Truy xuất một phần', CLARIFICATION: 'Cần làm rõ',
  BLOCKED: 'Bị chặn', FAILED: 'Không thành công', UNSUPPORTED: 'Ngoài khả năng hỗ trợ',
  INVALID_OUTPUT: 'Đầu ra không hợp lệ', PROVIDER_ERROR: 'Lỗi nhà cung cấp', RATE_LIMIT: 'Vượt giới hạn Gemini',
  FALLBACK: 'Câu trả lời dự phòng',
};
const guidance: Record<string, string> = {
  SCOPE_SET_NOT_EXPRESSIBLE_BY_OPERATION: 'Hãy nêu rõ phạm vi cần kiểm tra trong câu hỏi.',
  SOURCE_SET_NOT_EXPRESSIBLE_BY_OPERATION: 'Hãy nêu rõ nguồn log cần kiểm tra trong câu hỏi.',
  SCOPE_REQUIRED: 'Hãy nêu nguồn log hoặc phạm vi cần kiểm tra trong câu hỏi.',
  ENTITY_TYPE_AND_IDENTITY_SCOPE_NOT_COMPATIBLE: 'Phạm vi hiện tại không phù hợp với loại thực thể được hỏi.',
};

export function ResponsePanel({ result, select }: { result: WorkspaceResult; select: (reference: EvidenceRef) => void }) {
  const { response, interpretation } = result;
  const codes = new Map(response?.citations.map(citation => [citation.code, citation.reference]));
  const citation = (code: string, key: string | number = code) => {
    const ref = codes.get(code);
    return ref ? <button className="rag-citation" key={key} type="button" onClick={() => select(ref)}>[{code}]</button> : code;
  };
  const activities = response?.http_activities;
  const failure = response?.generation.error ?? interpretation?.provider_error;
  const state = failure === 'RATE_LIMIT' ? statuses.RATE_LIMIT :
    interpretation?.status === 'UNSUPPORTED' ? statuses.UNSUPPORTED :
      interpretation?.status === 'INVALID_OUTPUT' ? statuses.INVALID_OUTPUT : statuses[result.status];
  const scopeGuidance = [...result.diagnostics, interpretation?.reason ?? ''].map(code => guidance[code]).find(Boolean);
  return <article className="rag-response">
    {(result.status !== 'COMPLETE' || failure || response?.status === 'FALLBACK') && <div className="rag-actions">
      {state && <Tag>{state}</Tag>}
      {response?.status === 'FALLBACK' && <Tag>{statuses.FALLBACK}</Tag>}
    </div>}
    {(result.status === 'CLARIFICATION' || (failure && !response?.objective_results?.length)) && <Alert showIcon type={failure ? 'warning' : 'info'}
      title={failure ? statuses[failure] ?? 'Nhà cung cấp không xử lý được lượt này' : 'Cần bổ sung thông tin'}
      description={interpretation?.clarification} />}
    {scopeGuidance && <Alert showIcon type="info" title={scopeGuidance} />}
    {result.experiment && result.stages.length > 0 && <details className="rag-section">
      <summary>Các bước truy xuất</summary>
      <ul>{result.stages.map(stage => <li key={stage.number}>
        {stage.number}. {statuses[stage.status ?? ''] ?? stage.status}
        {stage.steps.map(step => <div key={step.step_id}>{step.operation} · {statuses[step.status] ?? step.status}</div>)}
      </li>)}</ul>
    </details>}
    {response && <>
      <div className="rag-answer"><AnswerMarkdown value={response.answer} citation={citation} /></div>
      {response.mode === 'INVESTIGATION' && (response.hypotheses ?? []).map(hypothesis => {
        const findings = response.findings.filter(f => f.hypothesis === hypothesis.hypothesis_id);
        return <section className="rag-section" key={hypothesis.hypothesis_id}>
          <h3>{hypothesis.hypothesis_id} · {hypothesis.statement}</h3>
          {findings.map((finding, index) => <p key={index}>{finding.text}{' '}
            {finding.citations.map((code, i) => citation(code, i))}</p>)}
        </section>;
      })}
      {response.mode === 'INVESTIGATION' && response.status === 'FALLBACK' && response.findings.some(f => !f.hypothesis) &&
        <section className="rag-section"><h3>Kết quả đã xác minh</h3>
          <ul>{response.findings.filter(f => !f.hypothesis).map((finding, index) => <li key={index}>
            {finding.text}{' '}{finding.citations.map((code, i) => citation(code, i))}
          </li>)}</ul>
        </section>}
      {response.mode === 'INVESTIGATION' && activities && <section className="rag-section"><h3>Hoạt động HTTP đã xác minh</h3>
        <p className="rag-muted">{activities.rows.length}/{activities.observed_events} sự kiện quan sát được</p>
        <div className="rag-table"><table><thead><tr><th>Giờ</th><th>Method</th><th>Path</th><th>Status</th><th>Nguồn</th></tr></thead>
          <tbody>{activities.rows.map((row, i) => <tr key={i}>
            <td>{row.time_ms === null ? '—' : new Date(row.time_ms).toLocaleString('vi-VN')}</td>
            <td>{row.method ?? '—'}</td><td>{row.path ?? '—'}</td><td>{row.status_code ?? '—'}</td><td>{citation(row.citation)}</td>
          </tr>)}</tbody></table></div>
      </section>}
      {response.mode === 'INVESTIGATION' && <HypothesisAssessment assessments={response.assessments} select={select} />}
      {response.objective_results?.map(row => {
        const coverage = response.coverage.find(item =>
          item.stage === row.stage && item.objective_id === row.objective_id);
        const facts = (row.facts ?? []).filter(fact => fact.kind !== 'aggregations');
        const events = facts.filter(fact => fact.kind === 'events');
        return <details className="rag-section" key={row.stage + ':' + row.objective_id}>
          <summary>{row.objective_id} · {row.retrieved_count} mục bằng chứng
            {events.length > 0 && ' · ' + events.length + ' bản ghi sự kiện'}</summary>
          {coverage && (coverage.complete ?? ['COMPLETE', 'EMPTY'].includes(coverage.status)) === false &&
            <p>Phạm vi truy xuất chưa đầy đủ.</p>}
          {!!coverage?.uncovered_seeds && <p>{coverage.uncovered_seeds} seed chưa được kiểm tra đầy đủ.</p>}
          {!!row.criteria && Object.keys(row.criteria).length > 0 &&
            <p>Bộ lọc truy xuất · {factText(row.criteria)}</p>}
          {!!facts.length && <div className="rag-table"><table>
            <thead><tr><th>Thời gian bản ghi (UTC)</th><th>Dữ kiện</th><th>Dẫn chứng</th></tr></thead>
            <tbody>{facts.map(fact => <tr key={fact.citation}>
              <td>{typeof fact.record_time_utc === 'string' ? fact.record_time_utc : '—'}</td>
              <td>{factText(Object.fromEntries(Object.entries(fact).filter(([key]) =>
                !['citation', 'stage', 'record_time_utc', 'record_time_ms'].includes(key))))}</td>
              <td>{citation(fact.citation)}</td>
            </tr>)}</tbody>
          </table></div>}
          {!!row.correlation_seeds?.length && <ul>{row.correlation_seeds.map(seed =>
            <li key={seed.rule + ':' + seed.record_id}>{seed.rule} · {seed.record_id} · {
              seed.status === 'MATCHED' ? 'Có cặp phù hợp' :
              seed.status === 'UNMATCHED' ? 'Không khớp trong phạm vi đã kiểm tra' : 'Chưa đủ dữ liệu để kiểm tra'
            }{!seed.complete && ' · chưa kiểm tra đầy đủ'}</li>)}</ul>}
          {row.citations.filter(code => !facts.some(fact => fact.citation === code)).map(code => citation(code))}
        </details>;
      })}
      {response.coverage.some(row => row.groups.length) &&
        <section className="rag-section"><h3>Thống kê đã xác minh</h3><ul>
        {response.coverage.filter(row => row.groups.length).map(row => <li key={row.stage + ':' + row.objective_id}>
          {row.exact_count !== null ? 'Số lượng: ' + row.exact_count : ''}
          {row.exists !== null ? ' · ' + row.exists : ''}
          {!!row.groups.length && <ul>{row.groups.map((group, index) => <li key={index}>
            {Object.entries(group).map(([key, value]) => key + ' ' + String(value ?? '—')).join(' · ')}
          </li>)}</ul>}
        </li>)}
      </ul></section>}
    </>}
  </article>;
}

type CitationRenderer = (code: string, key?: string | number) => ReactNode;

function factText(value: unknown): string {
  if (Array.isArray(value)) return value.map(factText).join(', ');
  if (value && typeof value === 'object') return Object.entries(value)
    .map(([key, item]) => key + ' = ' + factText(item)).join(' · ');
  return value === null || value === undefined ? '—' : String(value);
}

function AnswerMarkdown({ value, citation }: { value: string; citation: CitationRenderer }) {
  const inline = (text: string): ReactNode[] => {
    const tokens = text.split(/(\[E\d+\]|\*\*[^*\n]+\*\*|\x60[^\x60\n]+\x60|\*[^*\n]+\*)/g);
    return tokens.map((token, i) => {
      if (/^\[E\d+\]$/.test(token)) return citation(token.slice(1, -1), i);
      if (token.startsWith('**') && token.endsWith('**') && token.length > 4)
        return <strong key={i}>{inline(token.slice(2, -2))}</strong>;
      if (token.startsWith('\x60') && token.endsWith('\x60') && token.length > 2)
        return <code key={i}>{token.slice(1, -1)}</code>;
      if (token.startsWith('*') && token.endsWith('*') && token.length > 2)
        return <em key={i}>{inline(token.slice(1, -1))}</em>;
      return token;
    });
  };
  const lines = value.replace(/\r\n?/g, '\n').split('\n');
  const blocks: ReactNode[] = [];
  const cells = (line: string) => line.trim().replace(/^\|/, '').replace(/\|$/, '').split('|').map(s => s.trim());
  const tableRule = (line: string) => /^\s*\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)+\|?\s*$/.test(line);
  const listItem = (line: string) => /^\s*([-*+]|\d+\.)\s+(.+)$/.exec(line);
  for (let i = 0; i < lines.length;) {
    const line = lines[i] ?? '';
    const key = i;
    if (!line.trim()) { i++; continue; }
    if (/^\s*\x60{3}/.test(line)) {
      const body: string[] = [];
      i++;
      while (i < lines.length && !/^\s*\x60{3}/.test(lines[i] ?? '')) body.push(lines[i++] ?? '');
      if (i < lines.length) i++;
      blocks.push(<pre key={key}><code>{body.join('\n')}</code></pre>);
      continue;
    }
    if (i + 1 < lines.length && line.includes('|') && tableRule(lines[i + 1] ?? '')) {
      const header = cells(line);
      const rows: string[][] = [];
      i += 2;
      while ((lines[i] ?? '').includes('|')) rows.push(cells(lines[i++] ?? ''));
      blocks.push(<div className="rag-table" key={key}><table>
        <thead><tr>{header.map((cell, j) => <th key={j}>{inline(cell)}</th>)}</tr></thead>
        <tbody>{rows.map((row, j) => <tr key={j}>{header.map((_, k) => <td key={k}>{inline(row[k] ?? '')}</td>)}</tr>)}</tbody>
      </table></div>);
      continue;
    }
    const heading = /^\s*#{1,6}\s+(.+)$/.exec(line);
    if (heading?.[1]) { blocks.push(<h4 key={key}>{inline(heading[1])}</h4>); i++; continue; }
    const first = listItem(line);
    if (first) {
      const marker = first[1] ?? '';
      const ordered = /\d/.test(marker);
      const items: ReactNode[] = [];
      while (i < lines.length) {
        const item = listItem(lines[i] ?? '');
        if (!item?.[2] || /\d/.test(item[1] ?? '') !== ordered) break;
        items.push(<li key={i}>{inline(item[2])}</li>);
        i++;
      }
      blocks.push(ordered ? <ol key={key} start={parseInt(marker, 10)}>{items}</ol> : <ul key={key}>{items}</ul>);
      continue;
    }
    const paragraph = [line];
    i++;
    while (i < lines.length) {
      const next = lines[i] ?? '';
      if (!next.trim() || listItem(next) || /^\s*(#{1,6}\s|\x60{3})/.test(next) ||
        (next.includes('|') && tableRule(lines[i + 1] ?? ''))) break;
      paragraph.push(next);
      i++;
    }
    blocks.push(<p key={key}>{inline(paragraph.join(' '))}</p>);
  }
  return <>{blocks}</>;
}
