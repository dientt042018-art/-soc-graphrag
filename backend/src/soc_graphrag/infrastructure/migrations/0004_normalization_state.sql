ALTER TABLE raw_processing_state RENAME TO raw_processing_state_v3;

CREATE TABLE raw_processing_state (
    raw_record_id TEXT PRIMARY KEY NOT NULL REFERENCES raw_records (raw_record_id),
    status TEXT NOT NULL DEFAULT 'PENDING' CHECK (
        status IN ('PENDING', 'PROCESSING', 'COMPLETED', 'RETRY_WAIT', 'FAILED')
    ),
    created_at TEXT NOT NULL CHECK (
        length(created_at) = 27 AND substr(created_at, 20, 1) = '.' AND substr(created_at, 27, 1) = 'Z'
        AND substr(created_at, 21, 6) NOT GLOB '*[^0-9]*'
        AND strftime('%Y-%m-%dT%H:%M:%S', substr(created_at, 1, 19)) IS substr(created_at, 1, 19)
    ),
    updated_at TEXT NOT NULL CHECK (
        updated_at >= created_at AND length(updated_at) = 27
        AND substr(updated_at, 20, 1) = '.' AND substr(updated_at, 27, 1) = 'Z'
        AND substr(updated_at, 21, 6) NOT GLOB '*[^0-9]*'
        AND strftime('%Y-%m-%dT%H:%M:%S', substr(updated_at, 1, 19)) IS substr(updated_at, 1, 19)
    ),
    processing_run_id TEXT,
    processing_unit_id TEXT,
    snapshot_sha256 TEXT CHECK (
        snapshot_sha256 IS NULL OR
        (length(snapshot_sha256) = 64 AND snapshot_sha256 NOT GLOB '*[^0-9a-f]*')
    ),
    attempt_count INTEGER NOT NULL DEFAULT 0 CHECK (attempt_count >= 0),
    next_retry_at TEXT,
    stage TEXT,
    diagnostics_json TEXT NOT NULL DEFAULT '[]' CHECK (
        json_valid(diagnostics_json) AND json_type(diagnostics_json) = 'array'
    ),
    quality_decision TEXT NOT NULL DEFAULT 'NOT_EVALUATED' CHECK (
        quality_decision IN ('NOT_EVALUATED', 'READY', 'HOLD', 'RETRY')
    ),
    normalized_event_id TEXT UNIQUE REFERENCES normalized_events (event_id),
    CHECK ((status = 'RETRY_WAIT') = (next_retry_at IS NOT NULL)),
    CHECK (
        (status = 'PENDING' AND attempt_count = 0 AND processing_run_id IS NULL
            AND processing_unit_id IS NULL AND snapshot_sha256 IS NULL)
        OR
        (status <> 'PENDING' AND attempt_count > 0 AND processing_run_id IS NOT NULL
            AND processing_unit_id IS NOT NULL AND snapshot_sha256 IS NOT NULL)
    ),
    CHECK ((status = 'COMPLETED' AND quality_decision = 'READY') = (normalized_event_id IS NOT NULL)),
    CHECK (status <> 'COMPLETED' OR quality_decision IN ('READY', 'HOLD'))
) STRICT;

INSERT INTO raw_processing_state (raw_record_id, status, created_at, updated_at)
SELECT raw_record_id, status, created_at, updated_at FROM raw_processing_state_v3;
DROP TABLE raw_processing_state_v3;

CREATE INDEX raw_processing_by_status ON raw_processing_state (status, created_at, raw_record_id);
CREATE INDEX raw_processing_by_retry ON raw_processing_state (next_retry_at, created_at, raw_record_id)
    WHERE status = 'RETRY_WAIT';
