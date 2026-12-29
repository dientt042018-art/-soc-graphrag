import type { EntityNode, EventNode, GraphRelationship } from '../../../shared/api/explorer.api';

export type Mode = 'QUERY' | 'INVESTIGATION';
export type Source = { id: string; name: string; scopes: string[] };
export type Environment = { id: string; name: string; sources: Source[] };
export type WorkspaceContext = {
  target_id: string; target_name: string; environments: Environment[]; modes: Mode[];
  provider: { name: string; model: string; configured: boolean; cloud_allowed: boolean };
};
export type Seed = { kind: 'event' | 'entity'; id: string; projection_fingerprint?: string };
export type Authority = { target: string; environment: string; sources: string[]; scopes: string[]; start_ms: number; end_ms: number };
export type Filters = { source_ids: string[]; scope?: string; time?: { start_ms?: number; end_ms?: number } };
export type EvidenceKind = 'events' | 'entities' | 'relationships' | 'observations' | 'correlations' | 'aggregations' | 'normalized' | 'provenance';
export type EvidenceRef = { stage: number; kind: EvidenceKind; key: string };
export type EvidenceItem = { reference: EvidenceRef; data: Record<string, unknown> };
export type Citation = { code: string; reference: EvidenceRef };
export type Assessment = {
  hypothesis_id: string; activation_reason: string;
  status: 'SUPPORTED' | 'PARTIALLY_SUPPORTED' | 'CONTRADICTED' | 'NOT_OBSERVED' | 'INSUFFICIENT_EVIDENCE';
  retrieval_coverage: string; conditions: { requirement: string; expected: boolean; observed: boolean | null; met: boolean | null }[];
  supporting_evidence: EvidenceRef[]; contradicting_evidence: EvidenceRef[]; missing_evidence: string[]; limitations: string[];
};
export type WorkspaceResult = {
  contract_version: 'soc.graphrag.workspace.v2';
  evidence_response_id?: string;
  importable_evidence?: EvidenceRef[];
  effective_authority?: Authority;
  status: 'COMPLETE' | 'PARTIAL' | 'CLARIFICATION' | 'BLOCKED' | 'FAILED';
  context: { environment_id: string; graph_target_id: string; selected_source_id: string | null; selected_scope: string | null } | null;
  playbook: string | null;
  experiment?: { archive_grants?: Record<string, string>; initial_operations: number; follow_up_error: string | null };
  diagnostics: string[];
  metrics: Record<string, number | null>;
  interpretation: {
    status: string | null; reason: string | null; clarification: string | null;
    provider_error: string | null; objectives: { objective_id: string; expected_output: string }[];
  } | null;
  stages: {
    number: number; status: string | null; diagnostics: string[];
    plan: { contract_version: string; steps: {
      step_id: string; objective_id: string; operation: string; depends_on: string[];
    }[] } | null;
    steps: { step_id: string; operation: string; status: string; tool_calls?: number; diagnostics: string[] }[];
  }[];
  response: {
    contract_version: 'soc.response-generation.v2'; mode: Mode;
    status: string; retrieval_status: string; answer: string;
    findings: { text: string; citations: string[]; hypothesis: string }[]; citations: Citation[]; assessments: Assessment[];
    hypotheses?: { hypothesis_id: string; statement: string; basis_evidence: EvidenceRef[] }[];
    objective_results?: {
      stage: number; objective_id: string; retrieved_count: number; citations: string[];
      criteria?: Record<string, unknown>;
      facts?: ({ kind: string; citation: string } & Record<string, unknown>)[];
      correlation_seeds?: { record_id: string; rule: string; status: string; complete: boolean }[];
    }[];
    coverage: { stage: number; objective_id: string; output: string; status: string; exact_count: number | null;
      exists: boolean | null; uncovered_seeds: number; groups: Record<string, unknown>[];
      complete?: boolean; observed_count?: number | null; groups_truncated?: boolean; next_offset?: number | null }[];
    limitations: string[]; fallback_reason: string | null;
    generation: { llm_status: string; error: string | null; validation: Record<string, unknown> | null };
    http_activities: { observed_events: number; rows: {
      citation: string; time_ms: number | null; method: string | null; path: string | null; status_code: number | null;
    }[] } | null;
  } | null;
  evidence: EvidenceItem[];
  evidence_limited: boolean;
  graph: { events: EventNode[]; entities: EntityNode[]; relationships: GraphRelationship[] };
};

export const refKey = (ref: EvidenceRef) => JSON.stringify([ref.stage, ref.kind, ref.key]);
export const textField = (value: unknown) => typeof value === 'string' ? value : undefined;
