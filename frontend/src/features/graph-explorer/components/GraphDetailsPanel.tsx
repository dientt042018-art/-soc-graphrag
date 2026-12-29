import { Button, DatePicker, Descriptions, Segmented, Select, Typography } from 'antd';
import { useState } from 'react';
import { type CorrelationRule, type EventFilters, type EntityType, type EventNode,
  type ExplorerContext, type RelatedQuery } from '../../../shared/api/explorer.api';
import { eventFacts, eventTime, eventTimeKind, eventTypeLabel } from '../../../shared/components/evidence/EventOverview';
import type { PreviewQuery } from '../hooks/useGraphExplorer';
import type { GraphSelection } from '../../../shared/components/graph/graphTypes';
import type { GraphNode, GraphState } from '../graphState';

export function graphLabel(node: GraphNode) {
  return node.kind === 'event' ? eventTypeLabel(node.row.props.source_event_type) : node.row.props.identity_value;
}

function CopyCode({ value }: { value: string }) {
  return <Typography.Text code copyable={{ text: value }}>{value}</Typography.Text>;
}

const rules: Partial<Record<string, CorrelationRule>> = {
  alert: 'EC.01', dns: 'EC.02', ssh_login_accepted: 'EC.03-O',
};

const roles: Record<EntityType, string[]> = {
  IPAddress: ['SOURCE_IP', 'DESTINATION_IP', 'DNS_ANSWER_IP'],
  Account: ['HAS_ACCOUNT', 'ACTOR_ACCOUNT'],
  Device: ['SOURCE_DEVICE', 'TARGET_DEVICE', 'OBSERVED_ON'],
  Domain: ['QUERIES_DOMAIN', 'DNS_ANSWER_DOMAIN', 'TARGET_DOMAIN'],
  URL: ['REQUESTS_URL'],
};

export function GraphDetailsPanel({ graph, selected, context, busy, inspect, find, select, related: loadGroups, reset }: {
  graph: GraphState; selected: GraphSelection; context: ExplorerContext; busy: boolean;
  related: (query: RelatedQuery) => void; reset: () => void;
  inspect: (event: EventNode, trigger: HTMLElement) => void;
  find: (query: PreviewQuery) => void; select: (selection: GraphSelection) => void;
}) {
  const [filters, setFilters] = useState<EventFilters>({});
  const [groupMode, setGroupMode] = useState(false);
  const [templateId, setTemplateId] = useState<string>();
  const [role, setRole] = useState<string>();
  if (selected.kind === 'edge') {
    const pair = graph.overlays.get(selected.id);
    if (pair) return <>
      <h3>Tương quan {pair.rule} · {pair.rule_version}</h3>
      <p>{pair.outcome}</p>
      {pair.rule === 'EC.03-O' && <p>Ứng viên quan sát, chưa xác minh cùng phiên đăng nhập.</p>}
      <p>{pair.reason}</p>
      <p>Trường đối chiếu: {pair.fields.join(', ')}</p>
      <p>Phạm vi: {pair.coverage}</p>
      {[pair.seed_record_id, pair.matched_record_id].map((id, index) =>
        <Button key={id} type="link" onClick={() => select({ kind: 'node', id })}>
          {index ? 'Event đối chiếu' : 'Event gốc'} #{id.slice(-8)}
        </Button>)}
    </>;
    const edge = graph.edges.get(selected.id);
    if (!edge) return null;
    const source = graph.nodes.get(edge.record_id);
    const target = graph.nodes.get(edge.entity_id);
    return <>
      <h3>{edge.type}</h3>
      <Descriptions column={1} size="small" items={[
        { key: 'source', label: 'Từ Event', children: source && <Button type="link" onClick={() =>
          select({ kind: 'node', id: edge.record_id })}>{graphLabel(source)}</Button> },
        { key: 'target', label: 'Đến Entity', children: target && <Button type="link" onClick={() =>
          select({ kind: 'node', id: edge.entity_id })}>{graphLabel(target)}</Button> },
        { key: 'value', label: 'Giá trị quan sát', children: edge.props.observed_value },
        { key: 'path', label: 'Trường dữ liệu', children: edge.props.field_path },
      ]} />
      <details><summary>Thuộc tính kỹ thuật</summary>
        <dl>{Object.entries(edge.props).map(([key, value]) => <div key={key}>
          <dt>{key}</dt><dd><CopyCode value={String(value)} /></dd>
        </div>)}</dl>
      </details>
    </>;
  }
  const node = graph.nodes.get(selected.id);
  if (!node) return null;
  const choices = context.templates?.filter(t => node.kind === 'entity' && t.seed_type === node.row.props.entity_type) ?? [];
  const template = choices.find(t => t.id === templateId) ?? choices[0];
  function changeMode(next: boolean, id?: string) {
    reset();
    setGroupMode(next);
    setTemplateId(id);
    setFilters({ ...filters, source_event_type: undefined });
  }
  const links = [...graph.edges.values()].filter(edge =>
    node.kind === 'event' ? edge.record_id === selected.id : edge.entity_id === selected.id);
  const related = new Map(links.map(edge => {
    const id = node.kind === 'event' ? edge.entity_id : edge.record_id;
    return [id, graph.nodes.get(id)];
  }));
  const rule = node.kind === 'event' ? rules[node.row.props.source_event_type] : undefined;
  return <>
    <h3>{graphLabel(node)}</h3>
    {node.kind === 'event' ? <>
      <Descriptions column={1} size="small" items={[
        { key: 'time', label: 'Event time', children: eventTime(node.row.props) },
        { key: 'kind', label: 'Nguồn thời gian', children: eventTimeKind(node.row.props.time_kind) },
        { key: 'source', label: 'Nguồn', children: context.sources.find(source => source.source_id === node.row.props.source_id)?.name ?? '—' },
        ...eventFacts(node.row.props),
      ]} />
      <Button type="primary" onClick={event => inspect(node.row, event.currentTarget)}>Mở Evidence Inspector</Button>
      <div className="kg-detail-actions">
        <Button disabled={busy} onClick={() => find({ operation: 'GetEvent', record_id: selected.id })}>Entities</Button>
        {rule && <Button disabled={busy} onClick={() => find({ operation: 'CorrelateEvent',
          record_id: selected.id, rule })}>Tương quan {rule}</Button>}
      </div>
    </> : <>
      <Descriptions column={1} size="small" items={[
        { key: 'type', label: 'Loại Entity', children: node.row.props.entity_type },
        { key: 'scope', label: 'Verified scope', children: context.scopes.find(scope =>
          scope.token === node.row.props.identity_scope)?.label ?? 'Xem scope trong chi tiết kỹ thuật' },
        { key: 'semantics', label: 'Ngữ nghĩa', children: node.row.props.identity_semantics },
      ]} />
      <div className="kg-activity">
        <Segmented block size="small" value={groupMode ? 'related' : 'activities'}
          options={[{ label: 'Activities', value: 'activities' }, { label: 'Related Entities', value: 'related' }]}
          onChange={mode => changeMode(mode === 'related', template?.id)} />
        {groupMode && (template ? <>
          <Select aria-label="Hướng khai thác" value={template.id} virtual={false}
            options={choices.map(t => ({ label: t.label, value: t.id }))}
            onChange={id => changeMode(true, id)} />
          <span>{template.seed_role} → {template.related_role}</span>
          <span>{template.meaning}</span>
        </> : <span>Chưa hỗ trợ hướng khai thác cho loại Entity này.</span>)}
        <Select allowClear value={filters.source_event_type} placeholder="Loại Event" aria-label="Loại Event" options={(groupMode ? template?.event_types ?? [] : context.event_types).map(value =>
          ({ label: eventTypeLabel(value), value }))} onChange={source_event_type => { reset(); setFilters({ ...filters, source_event_type }); }} />
        {!groupMode && <Select allowClear placeholder="Vai trò" aria-label="Vai trò" value={role} onChange={value => { reset(); setRole(value); }}
          options={[...roles[node.row.props.entity_type], 'REFERENCES'].map(value => ({ value }))} />}
        <span>Giờ địa phương</span>
        <DatePicker.RangePicker showTime format="DD/MM/YY HH:mm:ss" onChange={range => {
          reset();
          setFilters({ ...filters, start_ms: range?.[0]?.valueOf(), end_ms: range?.[1]?.valueOf() });
        }} />
        {groupMode ? <Button type="primary" disabled={!template || busy}
          onClick={() => template && loadGroups({ operation: 'RelatedEntities', template_id: template.id,
            seed_id: selected.id, filters, offset: 0, limit: 10 })}>Xem nhóm</Button> :
        <Button type="primary" disabled={busy} onClick={() => find({ operation: 'ExpandEntity',
          entity_id: selected.id, role, filters, limit: 25, offset: 0 })}>Xem hoạt động</Button>}
      </div>
    </>}
    <section className="kg-detail-section">
      <h3>{node.kind === 'event' ? 'Thực thể liên quan' : 'Event liên quan'}</h3>
      {related.size === 0 && <p className="kg-muted">Chưa có kết nối trong đồ thị đang xem.</p>}
      <ul className="kg-links">{[...related].map(([id, item]) => item && <li key={id}>
        <button type="button" className="kg-text-button" onClick={() => select({ kind: 'node', id })}>{graphLabel(item)}</button>
      </li>)}</ul>

    </section>
    <details className="kg-detail-section"><summary>Định danh kỹ thuật</summary>
      <div><CopyCode value={selected.id} /></div>
      {node.kind === 'entity' && <div><CopyCode value={node.row.props.identity_scope} /></div>}
    </details>
  </>;
}
