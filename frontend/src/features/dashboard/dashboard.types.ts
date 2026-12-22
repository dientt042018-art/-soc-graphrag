export type Environment = {
  environment_id: string;
  name: string;
  status: 'ACTIVE' | 'DISABLED';
};

export type DashboardFilter = {
  environmentId: string;
  startMs?: number;
  endMs?: number;
};

export type DashboardSummary = {
  environment_id: string;
  generated_at: string;
  time_range: { start_ms: number | null; end_ms: number | null; missing_event_time: number };
  summary: { normalized_events: number; security_alerts: number; graph_events: number | null; data_sources: number };
  event_timeline: { bucket_start_ms: number; bucket_end_ms: number; total_events: number; security_alerts: number }[];
  event_types: { event_type: string; count: number }[];
  producer_distribution: { producer: string; count: number }[];
  recent_alerts: {
    event_id: string;
    event_time: number | null;
    signature: string | null;
    severity: string | number | null;
    source: string | null;
    source_ip: string | null;
    destination_ip: string | null;
  }[];
  graph_overview: { target_id: string; events: number; entities: number; relationships: number } | null;
  diagnostics: string[];
};
