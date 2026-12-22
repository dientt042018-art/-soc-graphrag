import { Alert, Button, Descriptions, Select, Typography } from 'antd';
import { useState } from 'react';
import { correlationRules, type CorrelationRule, type EntityNode, type EventNode,
  type EvidenceBundle, type ExplorerContext } from '../../../shared/api/explorer.api';
import { eventFacts, eventTime, eventTimeKind, eventTypeLabel } from '../../../shared/components/evidence/EventOverview';
import type { GraphSelection } from '../../../shared/components/graph/graphTypes';
import type { GraphNode, GraphState } from '../graphState';

export function graphLabel(node: GraphNode) {
  return node.kind === 'event' ? eventTypeLabel(node.row.props.source_event_type) : node.row.props.identity_value;
}

function CopyCode({ value }: { value: string }) {
  return <Typography.Text code copyable={{ text: value }}>{value}</Typography.Text>;
}

function CorrelationPanel({ result, busy, correlate }: {
  result: EvidenceBundle | null; busy: boolean; correlate: (rule: CorrelationRule) => void;
}) {
  const [rule, setRule] = useState<CorrelationRule>('EC.01');
  const matches = result?.data.correlations ?? [];
  return <section className="kg-detail-section">
    <h3>Tương quan sự kiện</h3>
    <p className="kg-muted">Kết quả tính toán, tách riêng khỏi các cạnh lưu trong Neo4j.</p>
    <div className="kg-detail-actions">
      <Select aria-label="Quy tắc tương quan" value={rule} virtual={false}
        onChange={setRule} options={correlationRules.map(value => ({ value, label: value }))} />
      <Button disabled={busy} onClick={() => correlate(rule)}>Kiểm tra</Button>
    </div>
    {result && <>
      <Alert showIcon type={result.status === 'ERROR' ? 'error' : result.status === 'UNAVAILABLE' ? 'warning' : 'info'}
        title={result.metadata.correlation_status ?? result.metadata.reason}
        description={result.metadata.correlation_reason ?? result.metadata.rule_limits} />
      {matches.length > 0 && <ul className="kg-links">{matches.map(match => {
        const event = result.data.events.find(row => row.props.record_id === match.matched_record_id);
        return <li key={match.matched_record_id}>
          <strong>{event ? eventTypeLabel(event.props.source_event_type) : match.outcome}</strong>
          {event && <div>{eventTime(event.props)}</div>}
          <div>{match.outcome} · {match.reason}</div>
          <details><summary>ID sự kiện</summary><CopyCode value={match.matched_record_id} /></details>
        </li>;
      })}</ul>}
    </>}
  </section>;
}

export function GraphDetailsPanel({ graph, selected, context, result, expansion, busy, inspect, expand, loadEvent,
  correlate, remove, select }: {
  graph: GraphState; selected: GraphSelection; context: ExplorerContext; result: EvidenceBundle | null;
  expansion: EvidenceBundle | null; busy: boolean;
  inspect: (event: EventNode, trigger: HTMLElement) => void; expand: (entity: EntityNode) => void;
  loadEvent: (event: EventNode) => void; correlate: (event: EventNode, rule: CorrelationRule) => void;
  remove: (id: string) => void; select: (selection: GraphSelection) => void;
}) {
  if (selected.kind === 'edge') {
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
  const links = [...graph.edges.values()].filter(edge =>
    node.kind === 'event' ? edge.record_id === selected.id : edge.entity_id === selected.id);
  const related = new Map(links.map(edge => {
    const id = node.kind === 'event' ? edge.entity_id : edge.record_id;
    return [id, graph.nodes.get(id)];
  }));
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
    </> : <>
      <Descriptions column={1} size="small" items={[
        { key: 'type', label: 'Loại Entity', children: node.row.props.entity_type },
        { key: 'scope', label: 'Verified scope', children: context.scopes.find(scope =>
          scope.token === node.row.props.identity_scope)?.label ?? 'Xem scope trong chi tiết kỹ thuật' },
        { key: 'semantics', label: 'Ngữ nghĩa', children: node.row.props.identity_semantics },
      ]} />
      <Button type="primary" disabled={busy} onClick={() => expand(node.row)}>Mở rộng thực thể</Button>
    </>}
    <section className="kg-detail-section">
      <h3>{node.kind === 'event' ? 'Thực thể liên quan' : 'Event liên quan'}</h3>
      {related.size === 0 && <p className="kg-muted">Chưa có kết nối trong đồ thị đang xem.</p>}
      <ul className="kg-links">{[...related].map(([id, item]) => item && <li key={id}>
        <button type="button" className="kg-text-button" onClick={() => select({ kind: 'node', id })}>{graphLabel(item)}</button>
      </li>)}</ul>
      {node.kind === 'entity' && expansion?.data.events.length ? <ul className="kg-links">
        {expansion.data.events.filter(event => !related.has(event.props.record_id)).map(event =>
          <li key={event.props.record_id}>
            <button className="kg-text-button" type="button" disabled={busy} onClick={() => loadEvent(event)}>
              {eventTypeLabel(event.props.source_event_type)} · {eventTime(event.props)}
            </button>
          </li>)}
      </ul> : null}
    </section>
    <details className="kg-detail-section"><summary>Định danh kỹ thuật</summary>
      <div><CopyCode value={selected.id} /></div>
      {node.kind === 'entity' && <div><CopyCode value={node.row.props.identity_scope} /></div>}
    </details>
    <Button size="small" disabled={busy} onClick={() => remove(selected.id)}>Xóa node khỏi đồ thị</Button>
    {node.kind === 'event' && <CorrelationPanel key={selected.id} result={result} busy={busy}
      correlate={rule => correlate(node.row, rule)} />}
  </>;
}
