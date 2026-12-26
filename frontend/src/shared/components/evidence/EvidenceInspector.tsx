import { requestJson } from '../../api/client';
import { Alert, Drawer, Skeleton, Tabs, Tag } from 'antd';
import { useEffect, useRef, useState } from 'react';
import { explore, type EventNode, type EvidenceBundle, type ExplorerContext, type RawEvidence } from '../../api/explorer.api';
import { EntityRelationshipPanel } from './EntityRelationshipPanel';
import { EventOverview, eventTime, eventTimeKind, eventTypeLabel } from './EventOverview';
import { NormalizedEventPanel } from './NormalizedEventPanel';
import { ProvenancePanel } from './ProvenancePanel';
import { RawLogPanel } from './RawLogPanel';
import { EventSubgraph } from './EventSubgraph';
import './evidence.css';

type EvidenceRead = { bundle: EvidenceBundle | null; error: string };
type InspectorContext = Pick<ExplorerContext, 'environment_id' | 'target_id' | 'environment_name' | 'sources'>;

function checkPin(bundle: EvidenceBundle, pinned: EventNode | undefined) {
  if (!pinned || bundle.status !== 'FOUND') return;
  const current = bundle.data.events[0]?.props;
  const expected = pinned.props;
  if (!expected.payload_sha256 || !expected.projection_fingerprint ||
      current?.payload_sha256 !== expected.payload_sha256 ||
      current.projection_fingerprint !== expected.projection_fingerprint ||
      current.source_id !== expected.source_id) {
    throw new EvidencePinMismatch();
  }
}

class EvidencePinMismatch extends Error {}

function readWorkspaceArchive(token: string, record_id: string, operation: 'GetEvent' | 'InspectEvidence',
  signal: AbortSignal, raw_ordinal?: number) {
  return requestJson<EvidenceBundle>('/api/v1/graphrag/experimental/archive', {
    method: 'POST', body: { token, record_id, operation, raw_ordinal }, signal, cache: 'no-store', sameOrigin: true,
  });
}
function useEvidence(operation: 'GetEvent' | 'InspectEvidence', recordId: string, context: InspectorContext,
  enabled: boolean, pinned: EventNode | undefined, archiveGrant?: string) {
  const [read, setRead] = useState<EvidenceRead | null>(null);
  useEffect(() => {
    if (!enabled) return;
    const controller = new AbortController();
    const pending = archiveGrant ? readWorkspaceArchive(archiveGrant, recordId, operation, controller.signal)
      : explore({ operation, record_id: recordId }, context, controller.signal);
    pending.then(bundle => {
      if (!controller.signal.aborted) {
        checkPin(bundle, pinned);
        setRead({ bundle, error: bundle.status === 'FOUND' ? '' : `${bundle.status} · ${bundle.metadata.reason}` });
      }
    }).catch(error => {
      if (!controller.signal.aborted) setRead({ bundle: null, error: error instanceof EvidencePinMismatch ?
        'Evidence Unavailable · Provenance không khớp trích dẫn.' : 'Không thể đọc bằng chứng từ Explorer.' });
    });
    return () => controller.abort();
  }, [operation, recordId, context, enabled, pinned, archiveGrant]);
  return read;
}

export function EvidenceInspector({ event, context, onClose, requirePin = false, graphPreview = false, archiveGrant }: {
  event: EventNode; context: InspectorContext; onClose: () => void; requirePin?: boolean; graphPreview?: boolean; archiveGrant?: string;
}) {
  const id = event.props.record_id;
  const [inspect, setInspect] = useState(false);
  const pin = requirePin ? event : undefined;
  const [readDetail, setReadDetail] = useState(false);
  const detail = useEvidence('GetEvent', id, context, !graphPreview || requirePin || readDetail, pin, archiveGrant);
  const archive = useEvidence('InspectEvidence', id, context, inspect && (!pin || detail?.bundle?.status === 'FOUND'), pin, archiveGrant);
  const [ordinal, setOrdinal] = useState<number>();
  const [raw, setRaw] = useState<RawEvidence | null>(null);
  const [rawError, setRawError] = useState('');
  const [rawLoading, setRawLoading] = useState(false);
  const rawRequest = useRef<AbortController | null>(null);
  useEffect(() => () => rawRequest.current?.abort(), []);

  const properties = detail?.bundle?.data.events[0]?.props ?? event.props;
  const source = context.sources.find(entry => entry.source_id === properties.source_id)?.name ?? properties.source_id;
  const normalized = archive?.error === '' ? archive.bundle?.data.normalized : null;
  const references = normalized?.raw_references ?? detail?.bundle?.provenance[id]?.raw_references ?? [];
  const selectedOrdinal = ordinal ?? references[0]?.ordinal;
  const status = properties.status_id;
  const success = properties.class_uid === 3002 && status === 1;

  function selectRaw(value: number) {
    rawRequest.current?.abort();
    setOrdinal(value);
    setRaw(null);
    setRawError('');
    setRawLoading(false);
  }

  async function loadRaw() {
    const reference = references.find(row => row.ordinal === selectedOrdinal);
    if (!reference) return;
    rawRequest.current?.abort();
    const controller = new AbortController();
    rawRequest.current = controller;
    setRawLoading(true);
    setRaw(null);
    setRawError('');
    try {
      const bundle = await (archiveGrant ? readWorkspaceArchive(archiveGrant, id, "InspectEvidence", controller.signal, reference.ordinal)
        : explore({ operation: 'InspectEvidence', record_id: id,
        raw_ordinal: reference.ordinal }, context, controller.signal));
      if (controller.signal.aborted) return;
      if (bundle.status !== 'FOUND') {
        setRawError(`${bundle.status} · ${bundle.metadata.reason}`);
        return;
      }
      checkPin(bundle, pin);
      const loaded = bundle.data.raw;
      if (bundle.data.traceability?.status !== 'VERIFIED' || !loaded ||
          loaded.raw_record_id !== reference.raw_record_id || loaded.payload_sha256 !== reference.payload_sha256) {
        setRawError('Raw reference trả về không khớp yêu cầu.');
        return;
      }
      setRaw(loaded);
    } catch (error) {
      if (!controller.signal.aborted) setRawError(error instanceof EvidencePinMismatch ?
        'Evidence Unavailable · Provenance không khớp trích dẫn.' : 'Không thể tải raw log.');
    } finally {
      if (!controller.signal.aborted) setRawLoading(false);
    }
  }

  const loading = <Skeleton active aria-label="Đang đọc bằng chứng" />;
  const notice = (error: string) => error ? <Alert type="warning" showIcon title={error} /> : null;
  const title = <div className="evidence-heading">
    <div>
      <div className="evidence-event-title">{eventTypeLabel(properties.source_event_type)}</div>
      <div className="evidence-heading-time">
        {eventTime(properties)} <span>· {eventTimeKind(properties.time_kind)}</span>
      </div>
    </div>
    {status !== undefined && <Tag color={success ? 'success' : undefined}>
      {success ? 'Success' : `Status ID ${status}`}
    </Tag>}
  </div>;
  return <Drawer title={title} open onClose={onClose} size="min(100vw, 700px)"
    rootClassName={graphPreview ? 'evidence-drawer evidence-drawer-graph' : 'evidence-drawer'}
    closable={{ placement: 'end', 'aria-label': 'Đóng chi tiết sự kiện' }}
    getContainer={false}>
    <div className="evidence-inspector">
      {detail?.error && notice(detail.error)}
      {pin && !detail ? loading : null}
      {(!pin || detail?.bundle?.status === 'FOUND') && <Tabs onChange={key => {
        if (key === 'graph' || key === 'entities') setReadDetail(true);
        if (['normalized', 'raw', 'provenance'].includes(key)) setInspect(true);
      }} items={[
        { key: 'overview', label: 'Overview',
          children: <EventOverview event={properties} sourceName={source} environmentName={context.environment_name} /> },
        { key: 'entities', label: 'Entities',
          children: detail ? detail.bundle?.status === 'FOUND' && <EntityRelationshipPanel data={detail.bundle.data} /> : loading },
        ...(graphPreview ? [{ key: 'graph', label: 'Graph', children: !detail ? loading :
          detail.bundle?.status === 'FOUND' ? <EventSubgraph bundle={detail.bundle} recordId={id} /> :
          notice('Không thể hiển thị đồ thị con đầy đủ.') }] : []),
        { key: 'normalized', label: 'JSON', children: !archive ? loading : normalized ?
          <NormalizedEventPanel json={normalized.payload_json} /> : notice(archive.error || 'Không có normalized event.') },
        { key: 'raw', label: 'Raw Log', children: !archive && !references.length ? loading : <>
          {archive?.error && notice(archive.error)}
          <RawLogPanel references={references} ordinal={selectedOrdinal} select={selectRaw} load={() => void loadRaw()}
            raw={raw} error={rawError} loading={rawLoading} />
        </> },
        { key: 'provenance', label: 'Provenance', children: !archive ? loading : <>
          {notice(archive.error)}
          <ProvenancePanel event={properties} bundle={archive.bundle} references={references} />
        </> },
      ]} />}
    </div>
  </Drawer>;
}
