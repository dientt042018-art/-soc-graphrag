CREATE TABLE normalized_events (
    event_id TEXT PRIMARY KEY NOT NULL CHECK (
        length(event_id) = 36 AND substr(event_id, 15, 1) = '5'
        AND substr(event_id, 20, 1) GLOB '[89ab]'
    ),
    processing_run_id TEXT NOT NULL CHECK (length(trim(processing_run_id)) > 0),
    processing_unit_id TEXT NOT NULL CHECK (length(trim(processing_unit_id)) > 0),
    environment_id TEXT NOT NULL,
    source_id TEXT NOT NULL,
    class_uid INTEGER NOT NULL CHECK (class_uid > 0),
    event_time INTEGER NOT NULL,
    payload_json TEXT NOT NULL CHECK (json_valid(payload_json) AND json_type(payload_json) = 'object'),
    payload_sha256 TEXT NOT NULL CHECK (length(payload_sha256) = 64 AND payload_sha256 NOT GLOB '*[^0-9a-f]*'),
    mapping_ref_json TEXT NOT NULL CHECK (json_valid(mapping_ref_json) AND json_type(mapping_ref_json) = 'object'),
    schema_version TEXT NOT NULL,
    schema_compile_version INTEGER NOT NULL CHECK (schema_compile_version > 0),
    schema_sha256 TEXT NOT NULL CHECK (length(schema_sha256) = 64 AND schema_sha256 NOT GLOB '*[^0-9a-f]*'),
    transform_revisions_json TEXT NOT NULL CHECK (
        json_valid(transform_revisions_json) AND json_type(transform_revisions_json) = 'array'
    ),
    validation_report BLOB NOT NULL CHECK (length(validation_report) > 0),
    validation_report_sha256 TEXT NOT NULL CHECK (
        length(validation_report_sha256) = 64 AND validation_report_sha256 NOT GLOB '*[^0-9a-f]*'
    ),
    validation_correlation_id TEXT NOT NULL CHECK (length(validation_correlation_id) > 0),
    validation_status TEXT NOT NULL CHECK (validation_status IN ('VALID', 'VALID_WITH_WARNINGS')),
    toolkit_version TEXT NOT NULL CHECK (length(toolkit_version) > 0),
    evidence_quality_status TEXT NOT NULL CHECK (evidence_quality_status = 'SATISFIED'),
    evidence_policy_id TEXT NOT NULL,
    evidence_policy_version TEXT NOT NULL,
    decision_policy_version TEXT NOT NULL,
    graph_eligible INTEGER NOT NULL CHECK (graph_eligible IN (0, 1)),
    stored_at TEXT NOT NULL,
    UNIQUE (environment_id, source_id, processing_run_id, processing_unit_id),
    FOREIGN KEY (source_id, environment_id) REFERENCES data_sources (source_id, environment_id)
) STRICT;

CREATE TABLE normalized_event_raw_refs (
    event_id TEXT NOT NULL REFERENCES normalized_events (event_id),
    raw_record_id TEXT NOT NULL REFERENCES raw_records (raw_record_id),
    ordinal INTEGER NOT NULL CHECK (ordinal >= 0),
    raw_ref_json TEXT NOT NULL CHECK (json_valid(raw_ref_json) AND json_type(raw_ref_json) = 'object'),
    PRIMARY KEY (event_id, ordinal)
) STRICT;

CREATE INDEX normalized_events_by_scope_time
    ON normalized_events (environment_id, source_id, event_time, event_id);
CREATE INDEX normalized_event_raw_refs_by_raw
    ON normalized_event_raw_refs (raw_record_id, event_id);
