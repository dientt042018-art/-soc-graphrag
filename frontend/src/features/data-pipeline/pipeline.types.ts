export type PipelineCounts = Record<
  'raw_records' | 'normalized_events' | 'graph_events' | 'quarantined_records',
  number | null
>;

export interface PipelineStatus {
  id: string;
  status: 'HEALTHY' | 'DEGRADED' | 'UNAVAILABLE' | 'UNKNOWN';
  count: number | null;
  diagnostic: string | null;
}

export interface PipelineSummary {
  environment_id: string;
  generated_at: string;
  summary: PipelineCounts;
  stages: PipelineStatus[];
  services: PipelineStatus[];
  source_statistics: { source_id: string; name: string; counts: PipelineCounts }[];
  recent_errors: {
    recorded_at: string;
    source_id: string;
    stage: 'QUARANTINE' | 'NORMALIZATION' | 'GRAPH_SYNC';
    code: string;
    record_reference: string;
  }[];
  diagnostics: string[];
}
