import { Alert, Descriptions, Tag } from 'antd';
import type { EvidenceBundle, EventProperties, RawReference } from '../../api/explorer.api';
import { scopeLabel } from './EventOverview';

export function ProvenancePanel({ event, bundle, references }: {
  event: EventProperties; bundle: EvidenceBundle | null; references: RawReference[];
}) {
  const trace = bundle?.status === 'FOUND' ? bundle.data.traceability : undefined;
  const verified = trace?.status === 'VERIFIED';
  const normalized = bundle?.data.normalized;
  const validation = trace?.validation.status ?? normalized?.validation_status;
  const scope = trace?.scope.status ?? event.scope_status;
  const rawReferences = trace?.raw_references ?? references;
  return <>
    <Alert showIcon type={verified ? 'success' : 'warning'}
      title={verified ? 'Traceability Verified' : 'Traceability: chưa xác minh'}
      description={verified ? 'Phạm vi: một Event và các archive reference của Event. Kết quả chỉ xác minh đường truy vết, không xác minh nguyên nhân hoặc tính xác thực của sự kiện.' : undefined} />
    <section className="evidence-surface">
      <h3>Kết quả xác minh</h3>
      <dl className="evidence-results">
        <div><dt>Validation</dt><dd>{validation ? <Tag color={validation === 'VALID' ? 'success' :
          validation === 'INVALID' ? 'error' : 'warning'}>{validation}</Tag> : '—'}</dd></div>
        <div><dt>Scope</dt><dd><Tag title={scope} color={scope === 'VERIFIED_REPLAY_SCOPE' ? 'cyan' : undefined}>
          {scopeLabel(scope)}
        </Tag></dd></div>
        <div><dt>OCSF Schema</dt><dd>{event.ocsf_schema_version ?? '—'}</dd></div>
        <div><dt>Mapping Version</dt><dd>{event.mapping_version ?? '—'}</dd></div>
        <div><dt>Raw References</dt><dd>{rawReferences.length}</dd></div>
      </dl>
    </section>
    <details className="evidence-details">
      <summary>Chi tiết kỹ thuật</summary>
      <Descriptions column={1} size="small" items={[
      { key: 'env', label: 'Environment ID', children: <code>{event.environment_id}</code> },
      { key: 'source', label: 'Source ID', children: <code>{event.source_id}</code> },
      { key: 'mapping', label: 'Mapping', children: [event.mapping_id, event.mapping_version].filter(Boolean).join(' · ') },
      { key: 'mappingSha', label: 'Mapping SHA-256', children: <code>{event.mapping_sha256}</code> },
      { key: 'schemaSha', label: 'Schema SHA-256', children: <code>{event.ocsf_schema_sha256}</code> },
      { key: 'reportSha', label: 'Validation report SHA-256',
        children: <code>{trace?.validation.report_sha256 ?? normalized?.validation_report_sha256 ?? '—'}</code> },
      { key: 'scope', label: 'Scope status', children: <code>{scope}</code> },
      { key: 'scopeReason', label: 'Scope diagnostic', children: trace?.scope.reason ?? '—' },
      { key: 'sha', label: 'Normalized SHA-256', children: <code>{normalized?.payload_sha256 ?? event.payload_sha256}</code> },
      { key: 'coverage', label: 'Evidence coverage', children: trace?.coverage ?? '—' },
      { key: 'lineage', label: 'Normalized lineage SHA-256',
        children: <code>{trace?.normalized_lineage_sha256 ?? event.normalized_lineage_sha256 ?? '—'}</code> },
      { key: 'fingerprint', label: 'Projection fingerprint',
        children: <code>{trace?.projection_fingerprint ?? event.projection_fingerprint ?? '—'}</code> },
      ]} />
    </details>
    <details className="evidence-details">
      <summary>Raw References ({rawReferences.length})</summary>
      {rawReferences.map(ref => <Descriptions key={ref.ordinal} title={`Ordinal ${ref.ordinal}`}
        column={1} size="small" items={[
          { key: 'id', label: 'Raw record ID', children: <code>{ref.raw_record_id}</code> },
          { key: 'sha', label: 'SHA-256', children: <code>{ref.payload_sha256}</code> },
          { key: 'pointer', label: 'Adaptation pointer', children: <code>{ref.adaptation_pointer ?? '—'}</code> },
        ]} />)}
    </details>
  </>;
}
