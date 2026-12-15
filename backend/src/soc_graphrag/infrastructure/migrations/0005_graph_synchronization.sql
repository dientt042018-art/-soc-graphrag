CREATE TABLE graph_sync_jobs (
    job_id TEXT PRIMARY KEY NOT NULL CHECK (length(job_id) = 36),
    target_id TEXT NOT NULL CHECK (length(target_id) = 36),
    database_id TEXT NOT NULL CHECK (length(database_id) > 0),
    database_name TEXT NOT NULL CHECK (length(database_name) > 0),
    generation TEXT NOT NULL CHECK (length(generation) = 36),
    owner_id TEXT NOT NULL CHECK (length(owner_id) = 36),
    owner_path_sha256 TEXT NOT NULL CHECK (length(owner_path_sha256) = 64 AND owner_path_sha256 NOT GLOB '*[^0-9a-f]*'),
    environment_id TEXT NOT NULL REFERENCES environments(environment_id),
    source_id TEXT,
    status TEXT NOT NULL CHECK (status IN ('QUEUED','RUNNING','COMPLETED','COMPLETED_WITH_ERRORS','INTERRUPTED','BLOCKED')),
    policy_sha256 TEXT NOT NULL CHECK (length(policy_sha256) = 64 AND policy_sha256 NOT GLOB '*[^0-9a-f]*'),
    policy_as_of TEXT NOT NULL,
    compatibility TEXT NOT NULL CHECK (json_valid(compatibility) AND json_type(compatibility) = 'object'),
    created_at TEXT NOT NULL,
    started_at TEXT,
    finished_at TEXT,
    block_reason TEXT,
    UNIQUE (job_id, target_id),
    FOREIGN KEY (source_id, environment_id) REFERENCES data_sources(source_id, environment_id),
    CHECK ((status IN ('QUEUED','RUNNING')) = (finished_at IS NULL)),
    CHECK ((status = 'BLOCKED') = (block_reason IS NOT NULL)),
    CHECK (status NOT IN ('RUNNING','COMPLETED','COMPLETED_WITH_ERRORS','INTERRUPTED') OR started_at IS NOT NULL)
) STRICT;

CREATE UNIQUE INDEX graph_sync_active_target ON graph_sync_jobs(target_id) WHERE status IN ('QUEUED','RUNNING','INTERRUPTED');
CREATE UNIQUE INDEX graph_sync_active_database ON graph_sync_jobs(database_id) WHERE status IN ('QUEUED','RUNNING','INTERRUPTED');
CREATE INDEX graph_sync_job_target_history ON graph_sync_jobs(target_id, created_at);
CREATE INDEX graph_sync_job_database_history ON graph_sync_jobs(database_id);

CREATE TABLE graph_sync_job_items (
    job_id TEXT NOT NULL REFERENCES graph_sync_jobs(job_id),
    event_id TEXT NOT NULL REFERENCES normalized_events(event_id),
    status TEXT NOT NULL CHECK (status IN ('PENDING','PROJECTING','PROJECTED','SKIPPED','FAILED','RETRY_WAIT','COMMIT_UNKNOWN')),
    attempts INTEGER NOT NULL DEFAULT 0 CHECK (attempts >= 0),
    expected_fingerprint TEXT CHECK (length(expected_fingerprint) = 64 AND expected_fingerprint NOT GLOB '*[^0-9a-f]*'),
    desired_fingerprint TEXT CHECK (length(desired_fingerprint) = 64 AND desired_fingerprint NOT GLOB '*[^0-9a-f]*'),
    outcome TEXT CHECK (outcome IN ('CREATED','UNCHANGED','SKIPPED')),
    skip_reason TEXT CHECK (skip_reason IN ('PARTIAL_WITHOUT_CANDIDATES','UNSUPPORTED_PROFILE')),
    error_code TEXT,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (job_id,event_id),
    CHECK ((status = 'PENDING') = (attempts = 0)),
    CHECK (status <> 'PENDING' OR desired_fingerprint IS NULL),
    CHECK (status NOT IN ('PROJECTED','COMMIT_UNKNOWN') OR desired_fingerprint IS NOT NULL),
    CHECK ((status IN ('PROJECTED','SKIPPED')) = (outcome IS NOT NULL)),
    CHECK (status <> 'PROJECTED' OR outcome IN ('CREATED','UNCHANGED')),
    CHECK ((status = 'SKIPPED') = (skip_reason IS NOT NULL)),
    CHECK (status <> 'SKIPPED' OR (outcome = 'SKIPPED' AND desired_fingerprint IS NULL)),
    CHECK ((status IN ('FAILED','RETRY_WAIT','COMMIT_UNKNOWN')) = (error_code IS NOT NULL))
) STRICT;

CREATE INDEX graph_sync_item_queue ON graph_sync_job_items(job_id,status,event_id);
CREATE INDEX graph_sync_item_history ON graph_sync_job_items(event_id,status,job_id);

CREATE TABLE graph_projection_state (
    target_id TEXT NOT NULL,
    event_id TEXT NOT NULL REFERENCES normalized_events(event_id),
    job_id TEXT NOT NULL,
    fingerprint TEXT NOT NULL CHECK (length(fingerprint) = 64 AND fingerprint NOT GLOB '*[^0-9a-f]*'),
    policy_sha256 TEXT NOT NULL CHECK (length(policy_sha256) = 64 AND policy_sha256 NOT GLOB '*[^0-9a-f]*'),
    policy_as_of TEXT NOT NULL,
    compatibility TEXT NOT NULL CHECK (json_valid(compatibility) AND json_type(compatibility) = 'object'),
    projected_at TEXT NOT NULL,
    PRIMARY KEY (target_id,event_id),
    FOREIGN KEY (job_id,target_id) REFERENCES graph_sync_jobs(job_id,target_id),
    FOREIGN KEY (job_id,event_id) REFERENCES graph_sync_job_items(job_id,event_id)
) STRICT;
