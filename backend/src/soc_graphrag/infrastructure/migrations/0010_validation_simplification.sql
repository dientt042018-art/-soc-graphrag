-- Remove mandatory investigative quality assessment from new normalized rows.
-- Preserve 0001-0009 and historical rows, including 0007 unknown-time records.
-- FIX.04 still requires real time on new rows. No data is deleted permanently.
CREATE TEMP TABLE _m010_guard (ok INTEGER NOT NULL CHECK (ok = 1));
-- Refuse to discard custom triggers or indexes on the rebuilt table, or to
-- trigger unforeseen side effects on the temporarily moved child rows.
INSERT INTO _m010_guard SELECT NOT EXISTS (
    SELECT 1 FROM main.sqlite_schema
    WHERE (type = 'trigger' AND tbl_name IN (
        'normalized_events', 'normalized_event_raw_refs', 'raw_processing_state',
        'graph_sync_job_items', 'graph_projection_state'
    ) AND name <> 'normalized_events_require_time_on_insert') OR (type = 'index' AND tbl_name = 'normalized_events'
        AND sql IS NOT NULL AND name <> 'normalized_events_by_scope_time')
);
CREATE TABLE normalized_events_new (
    event_id TEXT PRIMARY KEY NOT NULL CHECK (
        length(event_id) = 36 AND substr(event_id, 15, 1) = '5'
        AND substr(event_id, 20, 1) GLOB '[89ab]'
    ),
    processing_run_id TEXT NOT NULL CHECK (length(trim(processing_run_id)) > 0),
    processing_unit_id TEXT NOT NULL CHECK (length(trim(processing_unit_id)) > 0),
    environment_id TEXT NOT NULL,
    source_id TEXT NOT NULL,
    class_uid INTEGER NOT NULL CHECK (class_uid > 0),
    event_time INTEGER,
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
    validation_status TEXT NOT NULL CHECK (validation_status IN ('VALID', 'VALID_WITH_WARNINGS', 'INVALID')),
    toolkit_version TEXT NOT NULL CHECK (length(toolkit_version) > 0),
    evidence_quality_status TEXT NOT NULL CHECK (evidence_quality_status IN ('SATISFIED', 'NOT_ASSESSED')),
    evidence_policy_id TEXT NOT NULL,
    evidence_policy_version TEXT NOT NULL,
    decision_policy_version TEXT NOT NULL,
    graph_eligible INTEGER NOT NULL CHECK (graph_eligible IN (0, 1)),
    stored_at TEXT NOT NULL,
    CHECK (
        (event_time IS NOT NULL AND (validation_status IN ('VALID', 'VALID_WITH_WARNINGS')
            OR (validation_status = 'INVALID' AND evidence_quality_status = 'NOT_ASSESSED')))
        OR (
            event_time IS NULL AND validation_status = 'INVALID' AND class_uid = 3002
            AND json_extract(mapping_ref_json, '$.mapping_id') IS 'linux_auth.ssh_login_accepted'
            AND json_type(payload_json, '$.time') IS NULL
        )
    ),
    UNIQUE (environment_id, source_id, processing_run_id, processing_unit_id),
    FOREIGN KEY (source_id, environment_id) REFERENCES data_sources (source_id, environment_id)
) STRICT;

INSERT INTO normalized_events_new (
    event_id, processing_run_id, processing_unit_id, environment_id, source_id,
    class_uid, event_time, payload_json, payload_sha256, mapping_ref_json,
    schema_version, schema_compile_version, schema_sha256, transform_revisions_json,
    validation_report, validation_report_sha256, validation_correlation_id,
    validation_status, toolkit_version, evidence_quality_status,
    evidence_policy_id, evidence_policy_version, decision_policy_version,
    graph_eligible, stored_at
)
SELECT event_id, processing_run_id, processing_unit_id, environment_id, source_id,
    class_uid, event_time, payload_json, payload_sha256, mapping_ref_json,
    schema_version, schema_compile_version, schema_sha256, transform_revisions_json,
    validation_report, validation_report_sha256, validation_correlation_id,
    validation_status, toolkit_version, evidence_quality_status,
    evidence_policy_id, evidence_policy_version, decision_policy_version,
    graph_eligible, stored_at
FROM normalized_events;

INSERT INTO _m010_guard
    SELECT (SELECT count(*) FROM normalized_events_new) = (SELECT count(*) FROM normalized_events);

CREATE TEMP TABLE _m010_graph_projection_state AS SELECT * FROM main.graph_projection_state;
CREATE TEMP TABLE _m010_graph_sync_job_items AS SELECT * FROM main.graph_sync_job_items;
CREATE TEMP TABLE _m010_normalized_event_raw_refs AS SELECT * FROM main.normalized_event_raw_refs;
CREATE TEMP TABLE _m010_raw_processing_state AS SELECT * FROM main.raw_processing_state WHERE normalized_event_id IS NOT NULL;
DELETE FROM main.graph_projection_state;
DELETE FROM main.graph_sync_job_items;
DELETE FROM main.normalized_event_raw_refs;
DELETE FROM main.raw_processing_state WHERE normalized_event_id IS NOT NULL;

DROP TRIGGER normalized_events_require_time_on_insert;
DROP TABLE normalized_events;
ALTER TABLE normalized_events_new RENAME TO normalized_events;
CREATE INDEX normalized_events_by_scope_time
    ON normalized_events (environment_id, source_id, event_time, event_id);

INSERT INTO main.raw_processing_state SELECT * FROM temp._m010_raw_processing_state;
INSERT INTO _m010_guard SELECT (SELECT count(*) FROM main.raw_processing_state WHERE normalized_event_id IS NOT NULL) = (SELECT count(*) FROM temp._m010_raw_processing_state);
DROP TABLE temp._m010_raw_processing_state;
INSERT INTO main.normalized_event_raw_refs SELECT * FROM temp._m010_normalized_event_raw_refs;
INSERT INTO _m010_guard SELECT (SELECT count(*) FROM main.normalized_event_raw_refs) = (SELECT count(*) FROM temp._m010_normalized_event_raw_refs);
DROP TABLE temp._m010_normalized_event_raw_refs;
INSERT INTO main.graph_sync_job_items SELECT * FROM temp._m010_graph_sync_job_items;
INSERT INTO _m010_guard SELECT (SELECT count(*) FROM main.graph_sync_job_items) = (SELECT count(*) FROM temp._m010_graph_sync_job_items);
DROP TABLE temp._m010_graph_sync_job_items;
INSERT INTO main.graph_projection_state SELECT * FROM temp._m010_graph_projection_state;
INSERT INTO _m010_guard SELECT (SELECT count(*) FROM main.graph_projection_state) = (SELECT count(*) FROM temp._m010_graph_projection_state);
DROP TABLE temp._m010_graph_projection_state;
DROP TABLE temp._m010_guard;

-- Only new technical-policy rows may be inserted. Preserve the real Toolkit status.
CREATE TRIGGER normalized_events_require_time_on_insert
BEFORE INSERT ON normalized_events
WHEN NEW.event_time IS NULL
    OR json_type(NEW.payload_json, '$.time') IS NOT 'integer'
    OR json_extract(NEW.payload_json, '$.time') IS NOT NEW.event_time
    OR NEW.evidence_quality_status <> 'NOT_ASSESSED'
    OR NEW.evidence_policy_id <> 'technical-integrity'
    OR NEW.evidence_policy_version <> '1.0.0'
    OR NEW.decision_policy_version <> '2.0.0'
    OR json_valid(CAST(NEW.validation_report AS TEXT)) <> 1
    OR (NEW.validation_status = 'INVALID' AND (
        NOT EXISTS (SELECT 1 FROM json_each(CAST(NEW.validation_report AS TEXT), '$.validation.findings') WHERE json_extract(value, '$.level') = 'error')
        OR EXISTS (SELECT 1 FROM json_each(CAST(NEW.validation_report AS TEXT), '$.validation.findings')
            WHERE json_extract(value, '$.level') = 'error' AND (
                json_extract(value, '$.code') IS NOT 'validation_attribute_required_missing'
                OR coalesce(json_extract(value, '$.details.attribute_path'), json_extract(value, '$.details.attribute')) IS NULL
                OR coalesce(json_extract(value, '$.details.attribute_path'), json_extract(value, '$.details.attribute')) IN ('time', 'class_uid', 'activity_id', 'type_uid', 'category_uid', 'metadata', 'metadata.version')
            ))
    ))
BEGIN
    SELECT RAISE(ABORT, 'normalized event requires the current technical validation contract');
END;
