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
  SCOPE_SET_NOT_EXPRESSIBLE_BY_OPERATION: 'Thao tác này cần một verified scope cụ thể. Chọn scope phù hợp trong Advanced Filters rồi gửi lại.',
  SOURCE_SET_NOT_EXPRESSIBLE_BY_OPERATION: 'Thao tác này cần một nguồn cụ thể. Chọn nguồn phù hợp trong Advanced Filters rồi gửi lại.',
  SCOPE_REQUIRED: 'Chọn nguồn hoặc verified scope phù hợp để xác định phạm vi cho giá trị quan sát.',
  ENTITY_TYPE_AND_IDENTITY_SCOPE_NOT_COMPATIBLE: 'Chọn một verified scope tương thích với loại thực thể rồi gửi lại.',
};

export function ResponsePanel({ result, select }: { result: WorkspaceResult; select: (reference: EvidenceRef) => void }) {
  const { response, interpretation } = result;
  const codes = new Map(response?.citations.map(citation => [citation.code, citation.reference]));
  const citation = (code: string, key: string | number = code) => {
    const ref = codes.get(code);
    return ref ? <button className="rag-citation" key={key} type="button" onClick={() => select(ref)}>{code}</button> : code;
  };
  const activities = response?.http_activities;
  const failure = response?.generation.error ?? interpretation?.provider_error;
  const state = failure === 'RATE_LIMIT' ? statuses.RATE_LIMIT :
    interpretation?.status === 'UNSUPPORTED' ? statuses.UNSUPPORTED :
      interpretation?.status === 'INVALID_OUTPUT' ? statuses.INVALID_OUTPUT : statuses[result.status];
  const scopeGuidance = [...result.diagnostics, interpretation?.reason ?? ''].map(code => guidance[code]).find(Boolean);
  return <article className="rag-response">
    <header><h2>Kết quả</h2><div className="rag-actions">
      <Tag title={result.status}>{state}</Tag>
      {response && <Tag>Truy xuất · {response.retrieval_status}</Tag>}
      {response && <Tag title={response.generation.llm_status}>
        {statuses[response.status] ?? response.status}{response.generation.llm_status === 'INVALID_OUTPUT' ? ' · Đầu ra không hợp lệ' : ''}
      </Tag>}
      {result.playbook && <Tag>{result.playbook}</Tag>}
    </div></header>
    {(result.status === 'CLARIFICATION' || failure) && <Alert showIcon type={failure ? 'warning' : 'info'}
      title={failure ? statuses[failure] ?? 'Nhà cung cấp không xử lý được lượt này' : 'Cần bổ sung thông tin'}
      description={interpretation?.clarification ?? interpretation?.reason ?? result.diagnostics[0]} />}
    {scopeGuidance && <Alert showIcon type="info" title={scopeGuidance} />}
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
      {response.status === 'FALLBACK' && response.findings.some(f => !f.hypothesis) &&
        <section className="rag-section"><h3>Kết quả đã xác minh</h3>
          <ul>{response.findings.filter(f => !f.hypothesis).map((finding, index) => <li key={index}>
            {finding.text}{' '}{finding.citations.map((code, i) => citation(code, i))}
          </li>)}</ul>
        </section>}
      {activities && <section className="rag-section"><h3>Hoạt động HTTP đã xác minh</h3>
        <p className="rag-muted">{activities.rows.length}/{activities.observed_events} sự kiện quan sát được</p>
        <div className="rag-table"><table><thead><tr><th>Giờ</th><th>Method</th><th>Path</th><th>Status</th><th>Nguồn</th></tr></thead>
          <tbody>{activities.rows.map((row, i) => <tr key={i}>
            <td>{row.time_ms === null ? '—' : new Date(row.time_ms).toLocaleString('vi-VN')}</td>
            <td>{row.method ?? '—'}</td><td>{row.path ?? '—'}</td><td>{row.status_code ?? '—'}</td><td>{citation(row.citation)}</td>
          </tr>)}</tbody></table></div>
      </section>}
      <HypothesisAssessment assessments={response.assessments} select={select} />
      {!!response.objective_results?.length && <details className="rag-section">
        <summary>Kết quả truy xuất theo mục tiêu</summary>
        <ul>{(response.objective_results ?? []).map(row => <li key={row.stage + ':' + row.objective_id}>
          {row.objective_id} · {row.retrieved_count} bằng chứng{' '}
          {row.citations.map((code, i) => citation(code, i))}
        </li>)}</ul>
      </details>}
      {!!response.coverage.length && <section className="rag-section"><h3>Coverage</h3><ul>
        {response.coverage.map(row => <li key={row.stage + ':' + row.objective_id}>
          {row.objective_id} · {row.status}{row.exact_count !== null ? ' · ' + row.exact_count : ''}
          {row.exists !== null ? ' · ' + row.exists : ''}
          {row.uncovered_seeds ? ' · Chưa kiểm tra ' + row.uncovered_seeds + ' seed' : ''}
          {!!row.groups.length && <ul>{row.groups.map((group, index) => <li key={index}>
            {Object.entries(group).map(([key, value]) => key + ' ' + String(value ?? '—')).join(' · ')}
          </li>)}</ul>}
        </li>)}
      </ul></section>}
      {!!response.limitations.length && <section className="rag-section"><h3>Giới hạn</h3>
        <ul>{response.limitations.map(value => <li key={value}>{value}</li>)}</ul></section>}
    </>}
    {!!result.diagnostics.length && <details><summary>Chẩn đoán</summary><ul>
      {result.diagnostics.map(value => <li key={value}><code>{value}</code></li>)}
    </ul></details>}
  </article>;
}

type CitationRenderer = (code: string, key?: string | number) => ReactNode;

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
    const line = lines[i];
    const key = i;
    if (!line.trim()) { i++; continue; }
    if (/^\s*\x60{3}/.test(line)) {
      const body: string[] = [];
      i++;
      while (i < lines.length && !/^\s*\x60{3}/.test(lines[i])) body.push(lines[i++]);
      if (i < lines.length) i++;
      blocks.push(<pre key={key}><code>{body.join('\n')}</code></pre>);
      continue;
    }
    if (i + 1 < lines.length && line.includes('|') && tableRule(lines[i + 1])) {
      const header = cells(line);
      const rows: string[][] = [];
      i += 2;
      while (i < lines.length && lines[i].includes('|') && lines[i].trim()) rows.push(cells(lines[i++]));
      blocks.push(<div className="rag-table" key={key}><table>
        <thead><tr>{header.map((cell, j) => <th key={j}>{inline(cell)}</th>)}</tr></thead>
        <tbody>{rows.map((row, j) => <tr key={j}>{header.map((_, k) => <td key={k}>{inline(row[k] ?? '')}</td>)}</tr>)}</tbody>
      </table></div>);
      continue;
    }
    const heading = /^\s*#{1,6}\s+(.+)$/.exec(line);
    if (heading) { blocks.push(<h4 key={key}>{inline(heading[1])}</h4>); i++; continue; }
    const first = listItem(line);
    if (first) {
      const ordered = /\d/.test(first[1]);
      const items: ReactNode[] = [];
      while (i < lines.length) {
        const item = listItem(lines[i]);
        if (!item || /\d/.test(item[1]) !== ordered) break;
        items.push(<li key={i}>{inline(item[2])}</li>);
        i++;
      }
      blocks.push(ordered ? <ol key={key} start={parseInt(first[1], 10)}>{items}</ol> : <ul key={key}>{items}</ul>);
      continue;
    }
    const paragraph = [line];
    i++;
    while (i < lines.length && lines[i].trim() && !listItem(lines[i]) &&
      !/^\s*(#{1,6}\s|\x60{3})/.test(lines[i]) &&
      !(i + 1 < lines.length && lines[i].includes('|') && tableRule(lines[i + 1]))) paragraph.push(lines[i++]);
    blocks.push(<p key={key}>{inline(paragraph.join(' '))}</p>);
  }
  return <>{blocks}</>;
}
