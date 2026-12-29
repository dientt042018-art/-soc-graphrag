import { Button, Checkbox, Empty } from 'antd';
import { useState } from 'react';
import type { ExplorerContext, RelatedQuery, RelatedResult } from '../../../shared/api/explorer.api';
import { eventTime, eventTypeLabel } from '../../../shared/components/evidence/EventOverview';
import type { GraphState } from '../graphState';

const stamp = (ms: number) => new Date(ms).toLocaleString('vi-VN');

export function RelatedResults({ groups, witness, context, graph, related, add, back }: {
  groups: Extract<RelatedResult, { coverage: 'EXACT_GROUPS' }>;
  witness: Extract<RelatedResult, { coverage: 'DISTINCT_EVENT_PAGE' }> | null;
  context: ExplorerContext; graph: GraphState; related: (query: RelatedQuery) => void;
  add: (ids: Set<string>) => void; back: () => void;
}) {
  const [checked, setChecked] = useState(new Set<string>());
  const page = witness ?? groups;
  const q = page.selection;
  const target = groups.groups.find(g => g.entity.props.entity_id === q.related_id);
  const template = context.templates.find(t => t.id === q.template_id);
  const scope = (token: string) => context.scopes.find(s => s.token === token)?.label ?? token;
  return <>
    <div className="kg-preview-header">
      {witness && <Button size="small" onClick={back}>← Về danh sách nhóm</Button>}
      <strong>{target ? target.entity.props.identity_value : template?.label}</strong>
      {target && <span>{scope(target.entity.props.identity_scope)} · {graph.nodes.has(target.entity.props.entity_id)
        ? 'Đã có Entity' : 'Thêm cùng Entity này'}</span>}
      <span>{witness ? witness.events.length + ' Event trên trang' + (witness.complete ? ' · Đầy đủ' : ' · Một phần') :
        groups.group_count + ' nhóm · ' + groups.event_count + ' Event trong phạm vi'}</span>
      <span>{!witness && 'Đếm chính xác từng nhóm, không cộng dồn. '}Mỗi trang là một lần đọc riêng.</span>
      {witness && <Button type="primary" disabled={!checked.size} onClick={() => add(checked)}>
        Thêm bằng chứng ({checked.size})
      </Button>}
      <div className="kg-paging">
        <Button size="small" disabled={!q.offset} onClick={() =>
          related({ ...q, offset: Math.max(0, q.offset - q.limit) })}>Trang trước</Button>
        <span>{1 + Math.floor(q.offset / q.limit)}</span>
        <Button size="small" disabled={page.next_offset == null} onClick={() =>
          page.next_offset != null && related({ ...q, offset: page.next_offset })}>Trang sau</Button>
      </div>
    </div>
    {!(witness ? witness.events.length : groups.groups.length) &&
      <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="Không có kết quả trong lần đọc này." />}
    <ul className="kg-result-list">{witness ? witness.events.map(({ props }) => {
      const id = props.record_id;
      const present = graph.nodes.has(id);
      return <li key={id}><Checkbox checked={checked.has(id)} disabled={present && !!q.related_id && graph.nodes.has(q.related_id)}
        onChange={() => {
          const next = new Set(checked);
          if (next.has(id)) next.delete(id);
          else next.add(id);
          setChecked(next);
        }}>
        <strong>{eventTypeLabel(props.source_event_type)}</strong>{present && ' · Đã có Event'}<br />
        {eventTime(props)} · #{id.slice(-8)}<br />
        {context.sources.find(s => s.source_id === props.source_id)?.name}
      </Checkbox></li>;
    }) : groups.groups.map(({ entity: { props }, count, first_ms, last_ms }) =>
      <li key={props.entity_id}>
        <button className="kg-group" onClick={() =>
          related({ ...q, related_id: props.entity_id, offset: 0, limit: 5 })}>
          <strong>{props.identity_value} · {count} Event</strong>
          {graph.nodes.has(props.entity_id) && 'Đã có Entity'}
          <span>{props.entity_type} · {scope(props.identity_scope)}</span>
          {first_ms != null && last_ms != null && <span>{stamp(first_ms)} – {stamp(last_ms)}</span>}
          Xem bằng chứng →
        </button>
      </li>)}</ul>
  </>;
}
