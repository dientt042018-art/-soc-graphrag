import { Button, Empty, Tag } from 'antd';
import type { EventProperties } from '../../../shared/api/explorer.api';
import { eventFacts, eventTypeLabel } from '../../../shared/components/evidence/EventOverview';
import type { WorkspaceResult, EvidenceItem, EvidenceRef, Environment } from '../types/graphragTypes';
import { refKey, textField } from '../types/graphragTypes';

export function EvidenceList({ result, selected, select, environment }: {
  result: WorkspaceResult; selected: EvidenceRef | null; select: (ref: EvidenceRef) => void; environment: Environment;
}) {
  if (!result.evidence.length) return <Empty description="Lượt này không có bằng chứng để hiển thị." />;
  const codes = new Map(result.response?.citations.map(citation => [refKey(citation.reference), citation.code]));
  function label(item: EvidenceItem) {
    const props = item.data.props;
    const values = props && typeof props === 'object' ? props as Record<string, unknown> : item.data;
    const type = textField(values.source_event_type);
    const title = type ? eventTypeLabel(type) :
      textField(values.identity_value) ?? textField(item.data.type) ?? textField(item.data.rule) ?? item.reference.kind;
    const source = environment.sources.find(source => source.id === values.source_id)?.name;
    const date = typeof values.record_time_ms === 'number' ? new Date(values.record_time_ms).toLocaleString('vi-VN') : null;
    const summary = type ? eventFacts(values as EventProperties).slice(0, 3)
      .map(fact => fact.label + ': ' + fact.children).join(' · ') :
      typeof item.data.count === 'number' ? String(item.data.count) + ' sự kiện' :
      textField(item.data.outcome);
    return <><strong>{title}</strong>{source && <small>{source}</small>}{date && <small>{date}</small>}
      {summary && <small>{summary}</small>}</>;
  }
  return <ul className="rag-evidence-list">{result.evidence.map(item => {
    const id = refKey(item.reference);
    const code = codes.get(id);
    return <li key={id} data-selected={selected !== null && refKey(selected) === id}>
      <Button type="text" onClick={() => select(item.reference)}>
        <span className="rag-ref-label">{code && <Tag>{code}</Tag>}{label(item)}</span>
        <small>Stage {item.reference.stage} · {item.reference.kind}</small>
      </Button>
      {selected && refKey(selected) === id && <details><summary>Evidence reference</summary><code>{item.reference.key}</code></details>}
    </li>;
  })}</ul>;
}
