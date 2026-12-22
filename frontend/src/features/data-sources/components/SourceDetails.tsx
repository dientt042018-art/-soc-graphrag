import { Alert, Descriptions, Drawer, Skeleton, Table } from 'antd';
import { useEffect, useState } from 'react';
import { getSource, listBindings } from '../data-sources.api';
import type { Binding, Client, Source } from '../data-sources.types';
import { formatSourceTime, SourceStatus } from './SourceTable';

export function SourceDetails({ id, environment, clients, close }: {
  id: string;
  environment: string;
  clients: Client[];
  close: () => void;
}) {
  const [state, setState] = useState<{ source: Source; bindings: Binding[] } | 'error'>();
  useEffect(() => {
    const request = new AbortController();
    Promise.all([getSource(id, request.signal), listBindings(id, request.signal)])
      .then(([source, bindings]) => {
        if (!request.signal.aborted) setState({ source, bindings });
      })
      .catch(() => { if (!request.signal.aborted) setState('error'); });
    return () => request.abort();
  }, [id]);

  const names = new Map(clients.map(client => [client.client_id, client.name]));
  return <Drawer open title="Chi tiết nguồn" size="min(100vw, 680px)" onClose={close}>
    {!state && <div role="status" aria-label="Đang tải chi tiết nguồn"><Skeleton active /></div>}
    {state === 'error' && <Alert showIcon type="error" title="Không thể tải nguồn và binding." />}
    {state && state !== 'error' && <>
      <Descriptions column={1} bordered size="small" className="source-description" items={[
        { key: 'name', label: 'Name', children: state.source.name },
        { key: 'id', label: 'Source ID', children: state.source.source_id },
        { key: 'environment', label: 'Environment', children: environment },
        { key: 'type', label: 'Source Type Hint', children: state.source.source_type_hint ?? '—' },
        { key: 'producer', label: 'Producer Hint', children: state.source.producer_hint ?? '—' },
        { key: 'status', label: 'Status', children: <SourceStatus status={state.source.status} /> },
        { key: 'created', label: 'Created At', children: formatSourceTime(state.source.created_at) },
        { key: 'updated', label: 'Updated At', children: formatSourceTime(state.source.updated_at) },
      ]} />
      <h3>Bindings</h3>
      <Table<Binding> className="sources-table" size="small" rowKey="binding_id"
        dataSource={state.bindings} pagination={{ pageSize: 10, hideOnSinglePage: true }}
        locale={{ emptyText: 'Nguồn này chưa có binding.' }} columns={[
          { title: 'External Source ID', dataIndex: 'external_source_id' },
          { title: 'Client', key: 'client', render: (_, row) => names.get(row.client_id) ?? row.client_id },
          { title: 'Status', key: 'status', render: (_, row) => <SourceStatus status={row.status} /> },
        ]} expandable={{
          expandedRowRender: row => <Descriptions size="small" column={1} className="source-description" items={[
            { key: 'binding', label: 'Binding ID', children: row.binding_id },
            { key: 'client', label: 'Client ID', children: row.client_id },
            { key: 'created', label: 'Created At', children: formatSourceTime(row.created_at) },
            { key: 'updated', label: 'Updated At', children: formatSourceTime(row.updated_at) },
          ]} />,
        }} />
    </>}
  </Drawer>;
}
