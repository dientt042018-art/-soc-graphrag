import { Descriptions, Empty, Table } from 'antd';
import { Globe, Link, Network, Server, User } from 'lucide-react';
import type { EvidenceBundle } from '../../api/explorer.api';

const entityIcons = new Map([['Account', User], ['Device', Server], ['IPAddress', Network],
  ['Domain', Globe], ['URL', Link]]);

export function EntityRelationshipPanel({ data }: { data: EvidenceBundle['data'] }) {
  const entities = new Map(data.entities.map(({ props }) => [props.entity_id, props]));
  return <section className="evidence-surface">
    <h3>Related Entities</h3>
    {data.entities.length === 0 ? <Empty image={Empty.PRESENTED_IMAGE_SIMPLE}
      description="Không có Entity liên kết trong kết quả." /> : <div className="evidence-entities">
      {data.entities.map(({ props }) => {
        const Icon = entityIcons.get(props.entity_type) ?? Link;
        return <details key={props.entity_id} className="evidence-entity">
          <summary>
            <span className="evidence-entity-icon"><Icon size={16} aria-hidden /></span>
            <span><strong>{props.identity_value}</strong>
              <small>{props.entity_type === 'IPAddress' ? 'IP Address' : props.entity_type}
                {' · '}{props.identity_semantics === 'OBSERVED_LABEL' ? 'Observed Label' : props.identity_semantics}
              </small>
            </span>
          </summary>
          <Descriptions column={1} size="small" items={[
            { key: 'id', label: 'Entity ID', children: <code>{props.entity_id}</code> },
            { key: 'scope', label: 'Identity scope', children: <code>{props.identity_scope}</code> },
            { key: 'semantics', label: 'Identity semantics', children: <code>{props.identity_semantics}</code> },
          ]} />
        </details>;
      })}
    </div>}
    <h3 className="evidence-subsection">Relationships</h3>
    {data.relationships.length === 0 ? <Empty image={Empty.PRESENTED_IMAGE_SIMPLE}
      description="Không có cạnh vật lý trong kết quả." /> : <>
      <Table size="small" rowKey={row => row.props.rel_id} dataSource={data.relationships} pagination={false}
        tableLayout="fixed"
        columns={[
          { title: 'Relation', dataIndex: 'type' },
          { title: 'Target', render: (_, row) => entities.get(row.entity_id)?.identity_value ?? '—' },
        ]} />
      <details className="evidence-details">
        <summary>Chi tiết kỹ thuật của các cạnh</summary>
        {data.relationships.map(row => <Descriptions key={row.props.rel_id} title={row.type} column={1} size="small" items={[
          { key: 'rel', label: 'Relationship ID', children: <code>{row.props.rel_id}</code> },
          { key: 'event', label: 'Event ID', children: <code>{row.record_id}</code> },
          { key: 'entity', label: 'Entity ID', children: <code>{row.entity_id}</code> },
          { key: 'field', label: 'Trường quan sát', children: <code>{row.props.field_path}</code> },
          { key: 'value', label: 'Giá trị quan sát', children: row.props.observed_value },
        ]} />)}
      </details>
    </>}
  </section>;
}
