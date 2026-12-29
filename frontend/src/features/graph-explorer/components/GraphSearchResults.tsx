import { Alert, Button, Checkbox, Empty } from 'antd';
import { useState } from 'react';
import type { ExplorerContext } from '../../../shared/api/explorer.api';
import { eventTime, eventTypeLabel } from '../../../shared/components/evidence/EventOverview';
import type { Preview, PreviewQuery } from '../hooks/useGraphExplorer';
import { overlayId, type GraphState } from '../graphState';

export function GraphSearchResults({ preview, graph, context, find, add, disabled }: {
  preview: Preview; graph: GraphState; context: ExplorerContext; disabled: boolean;
  find: (query: PreviewQuery) => void; add: (preview: Preview, ids: Set<string>) => void;
}) {
  const [checked, setChecked] = useState(new Set<string>());
  const { query, bundle } = preview;
  const { data, metadata } = bundle;
  if (bundle.status === 'ERROR' || bundle.status === 'UNAVAILABLE') {
    return <Alert type="warning" title={metadata.reason} description={metadata.correlation_reason} />;
  }
  const rows = query.operation === 'FindEntities' || query.operation === 'GetEvent'
    ? data.entities.map(({ props }) => ({
      id: props.entity_id, label: props.identity_value,
      detail: [props.entity_type, context.scopes.find(scope => scope.token === props.identity_scope)?.label ??
        props.identity_scope, ...data.relationships.filter(edge => edge.entity_id === props.entity_id)
          .map(edge => edge.type + ' · ' + edge.props.field_path)].join(' · '),
    }))
    : data.events.filter(row => query.operation !== 'CorrelateEvent' ||
      data.correlations.some(pair => pair.matched_record_id === row.props.record_id)).map(({ props }) => {
      const pair = data.correlations.find(item => item.matched_record_id === props.record_id);
      return { id: props.record_id, label: eventTypeLabel(props.source_event_type),
        detail: [eventTime(props), context.sources.find(source => source.source_id === props.source_id)?.name,
          `#${props.record_id.slice(-8)}`, pair?.outcome, pair?.reason].filter(Boolean).join(' · ') };
    });
  const seed = data.entities[0]?.props;
  const next = metadata.next_offset;
  const title = query.operation === 'ExpandEntity' ? [seed?.identity_value,
    context.scopes.find(scope => scope.token === seed?.identity_scope)?.label, query.role].filter(Boolean).join(' · ') :
    query.operation === 'GetEvent' ? 'Entity và quan hệ vật lý' :
    query.operation === 'CorrelateEvent' ? 'Tương quan ' + query.rule : 'Tìm kiếm';
  return <>
    <div className="kg-preview-header">
      <strong>{title}</strong>
      {'record_id' in query && <span>Event gốc #{query.record_id.slice(-8)}</span>}
      <span>{rows.length} kết quả · {query.operation === 'CorrelateEvent' ? (metadata.complete ? 'Trong tập ứng viên đã xét' : 'Một phần · ứng viên đã xét') :
        next != null ? 'Còn trang sau' : 'offset' in query && query.offset ? 'Trang cuối' : metadata.complete ? 'Đầy đủ' :
        bundle.status === 'PARTIAL' ? 'Một phần' : 'Trang cuối'}</span>
      {query.operation === 'CorrelateEvent' && <span>{query.rule === 'EC.03-O'
        ? 'Ứng viên liên hệ, chưa xác minh cùng phiên.' : 'Tương quan không tạo cạnh vật lý.'}</span>}
      <Button type="primary" disabled={disabled || !checked.size} onClick={() => {
        add(preview, checked);
        setChecked(new Set());
      }}>Thêm vào đồ thị ({checked.size})</Button>
      {'offset' in query && <div className="kg-paging">
        <Button size="small" disabled={disabled || !query.offset} onClick={() =>
          find({ ...query, offset: Math.max(0, query.offset - query.limit) })}>Trang trước</Button>
        <span>{1 + Math.floor(query.offset / query.limit)}</span>
        <Button size="small" disabled={disabled || next == null} onClick={() =>
          next != null && find({ ...query, offset: next })}>Trang sau</Button>
      </div>}
    </div>
    {!rows.length && <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description={metadata.correlation_status ?? 'Không có kết quả.'} />}
    <ul className="kg-result-list">{rows.map(row => {
      const present = graph.nodes.has(row.id);
      const pair = data.correlations.find(p => p.matched_record_id === row.id);
      const linked = pair && graph.overlays.has(overlayId(pair));
      return <li key={row.id}>
        <Checkbox disabled={disabled || (pair ? linked : present)}
          checked={checked.has(row.id)} onChange={() => {
            const ids = new Set(checked);
            if (ids.has(row.id)) ids.delete(row.id);
            else ids.add(row.id);
            setChecked(ids);
          }}>
          <strong>{row.label}</strong>{present && ' · Đã có node'}{linked && ' · Đã có tương quan'}<br />{row.detail}
        </Checkbox>
      </li>;
    })}</ul>
  </>;
}
