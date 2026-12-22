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
  | { operation: 'ExpandEntity'; entity_id: string; filters: EventFilters; limit: number; offset: number }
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
