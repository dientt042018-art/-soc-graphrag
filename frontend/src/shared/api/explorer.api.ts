import { requestJson } from './client';

export type EventProperties = Record<string, string | number | string[] | undefined> & {
  record_id: string;
  source_id: string;
  environment_id: string;
  source_event_type: string;
  class_uid: number;
  time_kind: string;
  record_time_ms?: number;
  scope_status: string;
};
export type EventNode = { labels: string[]; props: EventProperties };
export const entityTypes = ['IPAddress', 'Account', 'Device', 'Domain', 'URL'] as const;
export type EntityType = typeof entityTypes[number];
export type EntityNode = {
  labels: string[];
  props: {
    entity_id: string; entity_type: EntityType; identity_scope: string;
    identity_value: string; identity_semantics: string; environment_id: string;
  };
};
export type GraphRelationship = {
  record_id: string; entity_id: string; type: string;
  props: Record<string, string | number | boolean> & { rel_id: string; field_path: string; observed_value: string };
};
export const correlationRules = ['EC.01', 'EC.02', 'EC.03-O', 'EC.03', 'EC.04', 'EC.05'] as const;
export type CorrelationRule = typeof correlationRules[number];
export type SourceOption = { source_id: string; name: string };
export type ExplorerContext = {
  environment_id: string;
  environment_name: string;
  target_id: string;
  sources: SourceOption[];
  scopes: { token: string; label: string }[];
  event_types: string[];
  templates: Exploration[];
};
export type RawReference = {
  ordinal: number; raw_record_id: string; payload_sha256: string; adaptation_pointer?: string | null;
};
export type RawEvidence = {
  raw_record_id: string; payload_sha256: string; content_type: string; payload_size_bytes: number;
  received_at: string; payload_encoding: 'base64'; payload: string;
};
export type EventFilters = {
  source_id?: string; source_event_type?: string; scope?: string;
  observed_ip?: string; observed_account?: string; start_ms?: number; end_ms?: number;
};
export type ExplorerOperation =
  | { operation: 'FindEvents'; filters: EventFilters; limit: number; offset: number }
  | { operation: 'FindEntities'; entity_type: EntityType; value?: string; scope?: string; limit: number; offset: number }
  | { operation: 'ExpandEntity'; role?: string; entity_id: string; filters: EventFilters; limit: number; offset: number }
  | { operation: 'GetEvent'; record_id: string }
  | { operation: 'CorrelateEvent'; record_id: string; rule: CorrelationRule }
  | { operation: 'InspectEvidence'; record_id: string; raw_ordinal?: number };

export type EvidenceBundle = {
  version: string;
  status: 'FOUND' | 'EMPTY' | 'PARTIAL' | 'UNAVAILABLE' | 'ERROR';
  operation: ExplorerOperation['operation'];
  context: Pick<ExplorerContext, 'environment_id' | 'target_id'>;
  data: {
    events: EventNode[];
    entities: EntityNode[];
    relationships: GraphRelationship[];
    correlations: {
      seed_record_id: string; matched_record_id: string; rule: CorrelationRule; rule_version: string | null;
      reason: string; outcome: string; physical_edge: false;
    }[];
    normalized: {
      payload_json: string; payload_sha256: string; validation_status: string;
      validation_report_sha256: string; raw_references: RawReference[];
    } | null;
    raw: RawEvidence | null;
    traceability?: {
      status: 'VERIFIED';
      coverage: string;
      normalized_lineage_sha256: string;
      projection_fingerprint: string;
      validation: { status: string; report_sha256: string };
      scope: { status: string; reason: string | null };
      raw_references: RawReference[];
    };
  };
  provenance: Record<string, { raw_references: RawReference[] }>;
  metadata: {
    reason: string; next_offset: number | null; complete: boolean;
    coverage?: string; rule_fields?: string[];
    correlation_status?: string; correlation_reason?: string | null; rule_limits?: string | null;
  };
};

export type SubgraphRequest = { filters?: EventFilters; record_ids?: string[]; entity_ids?: string[] };
export type VisualizationBundle = Pick<EvidenceBundle['data'], 'events' | 'entities' | 'relationships'> & {
  version: 'graph-visualization-1.0.0'; context: EvidenceBundle['context']; complete: boolean;
  total: { nodes: number; relationships: number };
};

export async function getSubgraph(request: SubgraphRequest, context: EvidenceBundle['context'], signal: AbortSignal) {
  const result = await requestJson<VisualizationBundle>('/api/explorer', {
    method: 'POST', body: { operation: 'GetSubgraph', ...request }, signal, sameOrigin: true, cache: 'no-store',
  });
  if (result.version !== 'graph-visualization-1.0.0' ||
      result.context.environment_id !== context.environment_id || result.context.target_id !== context.target_id ||
      [...result.events, ...result.entities].some(row => row.props.environment_id !== context.environment_id)) {
    throw new Error('Unexpected graph visualization context');
  }
  return result;
}

export function getExplorerContext(signal: AbortSignal) {
  return requestJson<ExplorerContext>('/api/explorer/context', { signal, sameOrigin: true, cache: 'no-store' });
}

export async function explore(operation: ExplorerOperation, context: EvidenceBundle['context'], signal: AbortSignal) {
  const bundle = await requestJson<EvidenceBundle>('/api/explorer', {
    method: 'POST', body: operation, signal, sameOrigin: true, cache: 'no-store',
  });
  if (bundle.version !== 'evidence-bundle-1.0.0' || bundle.operation !== operation.operation ||
      bundle.context.environment_id !== context.environment_id || bundle.context.target_id !== context.target_id) {
    throw new Error('Explorer context or contract changed');
  }
  const recordId = operation.operation === 'GetEvent' || operation.operation === 'InspectEvidence'
    ? operation.record_id : null;
  if (bundle.data.events.some(({ props }) => props.environment_id !== context.environment_id ||
      (recordId !== null && props.record_id !== recordId)) ||
      bundle.data.entities.some(({ props }) => props.environment_id !== context.environment_id) ||
      (operation.operation === 'CorrelateEvent' && bundle.data.correlations.some(row =>
        row.seed_record_id !== operation.record_id || row.rule !== operation.rule || row.physical_edge !== false))) {
    throw new Error('Explorer returned evidence outside the request');
  }
  return bundle;
}

export type EvidenceRefs = { records: { record_id: string; pin: string }[]; entity_ids: string[] };
export type SharedEventsQuery = {
  left: string; right: string; left_role: string; right_role: string;
  filters: EventFilters; limit: number; offset: number;
};
type Resolution = Omit<VisualizationBundle, 'total'> & {
  operation: 'ResolveEvidence' | 'SharedEvents'; reason: string; coverage: string;
  snapshot: 'REQUEST_TRANSACTION'; policy_sha256: string; next_offset: number | null;
};

export async function resolveEvidence(refs: EvidenceRefs, context: ExplorerContext, signal: AbortSignal) {
  const result = await requestJson<Resolution>('/api/explorer', {
    method: 'POST', body: { operation: 'ResolveEvidence', ...refs }, signal, sameOrigin: true, cache: 'no-store',
  });
  if (result.operation !== 'ResolveEvidence' || result.version !== 'graph-visualization-1.0.0' ||
    result.context.environment_id !== context.environment_id || result.context.target_id !== context.target_id) {
    throw new Error('Phạm vi Explorer đã thay đổi.');
  }
  if (!result.complete || result.coverage !== 'INDUCED' || result.reason !== 'RESOLVED') {
    throw new Error(result.reason === 'STALE' ? 'Phiên bản Event đã thay đổi.' :
      result.reason === 'BUDGET' ? 'Vượt ngân sách xác minh.' : 'Bằng chứng không khả dụng.');
  }
  const relIds = new Set(result.relationships.map(edge => edge.props.rel_id));
  if (relIds.size !== result.relationships.length || [...relIds].some(id => !id)) {
    throw new Error('Định danh cạnh không hợp lệ.');
  }
  const pins = new Map(refs.records.map(r => [r.record_id, r.pin]));
  const entities = new Set(refs.entity_ids);
  for (const { props } of result.events) {
    if (props.environment_id !== context.environment_id || !pins.has(props.record_id) ||
        pins.get(props.record_id) !== props.projection_fingerprint) throw new Error('Event hoặc pin không khớp.');
    pins.delete(props.record_id);
  }
  for (const { props } of result.entities) {
    if (props.environment_id !== context.environment_id || !entities.delete(props.entity_id)) {
      throw new Error('Entity ngoài lựa chọn.');
    }
  }
  if (pins.size || entities.size) throw new Error('Thiếu bằng chứng đã chọn.');
  return result;
}

export type Exploration = {
  id: string; label: string; seed_type: EntityType; seed_role: string;
  related_type: EntityType; related_role: string; event_types: string[]; meaning: string;
};
export type RelatedQuery = {
  operation: 'RelatedEntities'; template_id: string; seed_id: string; related_id?: string;
  filters: Pick<EventFilters, 'source_event_type' | 'start_ms' | 'end_ms'>; offset: number; limit: number;
};
type Group = { entity: EntityNode; count: number; first_ms: number | null; last_ms: number | null };
type RelatedPage = Pick<Resolution, 'context' | 'snapshot' | 'reason' | 'coverage' | 'complete' | 'next_offset'> & {
  operation: 'RelatedEntities'; selection: RelatedQuery;
} & ({ coverage: 'EXACT_GROUPS'; groups: Group[]; event_count: number; group_count: number } |
  { coverage: 'DISTINCT_EVENT_PAGE'; events: EventNode[]; entities: EntityNode[]; relationships: GraphRelationship[] });

export async function exploreRelated(query: RelatedQuery, context: ExplorerContext, signal: AbortSignal) {
  const result = await requestJson<RelatedPage>('/api/explorer', {
    method: 'POST', body: query, signal, sameOrigin: true, cache: 'no-store',
  });
  if (result.context.target_id !== context.target_id || result.context.environment_id !== context.environment_id ||
      result.operation !== query.operation) throw new Error('Phạm vi Explorer đã thay đổi.');
  if (result.reason === 'BUDGET') throw new Error('Vượt ngân sách đọc. Chọn cả hai mốc thời gian và thu hẹp khoảng.');
  const q = result.selection;
  if (!q || q.seed_id !== query.seed_id || q.template_id !== query.template_id || q.related_id !== query.related_id ||
      q.limit !== query.limit || q.offset !== query.offset || q.filters.start_ms !== query.filters.start_ms ||
      q.filters.end_ms !== query.filters.end_ms || q.filters.source_event_type !== query.filters.source_event_type) {
    throw new Error('Không xác minh được điều kiện khai thác.');
  }
  const valid = (node: EntityNode | EventNode) => node.props.environment_id === context.environment_id;
  if (result.coverage === 'EXACT_GROUPS' && !q.related_id && result.complete &&
      result.groups.every(g => valid(g.entity) && g.entity.props.entity_id !== q.seed_id)) return result;
  if (result.coverage === 'DISTINCT_EVENT_PAGE' && q.related_id && result.events.every(valid) &&
      result.entities.every(valid) && result.entities.length === 2 &&
      [q.seed_id, q.related_id].every(id => result.entities.some(n => n.props.entity_id === id))) return result;
  throw new Error('Bằng chứng không khả dụng.');
}
export type RelatedResult = Awaited<ReturnType<typeof exploreRelated>>;

export type TimelineQuery = {
  operation: 'Timeline'; source_event_type: string; source_id?: string; scope?: string;
  from_ms: number; to_exclusive_ms: number; bucket_ms: number; timezone: string;
  bucket?: number; offset: number; limit: number;
};
type TimeResult = {
  context: ExplorerContext; selection: TimelineQuery; reason: string; read_ms: number; total: number;
  complete: boolean; next_offset: number | null; from_ms: number; to_exclusive_ms: number;
} & ({ coverage: 'EXACT_HISTOGRAM'; counts: number[] } | { coverage: 'EVENT_PAGE'; events: EventNode[] });

export async function readTimeline(body: TimelineQuery, ctx: ExplorerContext, signal: AbortSignal) {
  const r = await requestJson<TimeResult>('/api/explorer', {
    method: 'POST', body, signal, sameOrigin: true, cache: 'no-store',
  });
  if (r.reason === 'BUDGET') throw new Error('Vượt ngân sách. Hãy thu hẹp khoảng thời gian.');
  const start = body.from_ms + (body.bucket ?? 0) * body.bucket_ms;
  const end = body.bucket == null ? body.to_exclusive_ms : Math.min(start + body.bucket_ms, body.to_exclusive_ms);
  if (ctx.target_id !== r.context.target_id || ctx.environment_id !== r.context.environment_id ||
      !r.selection || Object.keys(body).some(k => r.selection[k as keyof TimelineQuery] !== body[k as keyof TimelineQuery]) ||
      start !== r.from_ms || end !== r.to_exclusive_ms) throw new Error('Không xác minh được phạm vi Timeline.');
  if (body.bucket == null && r.coverage === 'EXACT_HISTOGRAM' && r.complete &&
      r.counts.reduce((a, b) => a + b, 0) === r.total) return r;
  if (body.bucket != null && r.coverage === 'EVENT_PAGE' && r.events.every(({ props: p }) =>
    p.environment_id === ctx.environment_id && p.source_event_type === body.source_event_type &&
    (!body.source_id || p.source_id === body.source_id) && p.record_time_ms != null &&
    start <= p.record_time_ms && p.record_time_ms < end)) return r;
  throw new Error('Kết quả Timeline không hợp lệ.');
}
