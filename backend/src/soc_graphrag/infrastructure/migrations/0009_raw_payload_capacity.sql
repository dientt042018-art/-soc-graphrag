-- Increase raw payload capacity to 512 KiB. Keep migrations 0001–0008 intact.
-- Executed atomically by the existing migration runner with foreign keys enabled.
-- Preserve all raw rows, receipts, quarantine records, processing state and normalized raw links.
CREATE TEMP TABLE _m009_guard (ok INTEGER NOT NULL CHECK (ok = 1));
INSERT INTO _m009_guard SELECT NOT EXISTS (
    SELECT 1 FROM main.sqlite_schema
    WHERE (type = 'trigger' AND tbl_name IN ('raw_records', 'raw_quarantine', 'raw_delivery_receipts', 'raw_processing_state', 'normalized_event_raw_refs')
        AND name NOT IN ('raw_records_no_update', 'raw_records_no_delete', 'raw_delivery_receipts_no_update', 'raw_delivery_receipts_no_delete', 'raw_quarantine_no_update', 'raw_quarantine_no_delete', 'raw_quarantine_receipt_link'))
       OR (type = 'index' AND tbl_name = 'raw_records' AND sql IS NOT NULL)
);
CREATE TABLE raw_records_new (
    raw_record_id TEXT PRIMARY KEY NOT NULL CHECK (
        length(raw_record_id) = 36 AND length(replace(raw_record_id, '-', '')) = 32
        AND replace(raw_record_id, '-', '') NOT GLOB '*[^0-9a-f]*'
        AND substr(raw_record_id, 9, 1) = '-' AND substr(raw_record_id, 14, 1) = '-'
        AND substr(raw_record_id, 19, 1) = '-' AND substr(raw_record_id, 24, 1) = '-'
        AND substr(raw_record_id, 15, 1) = '4' AND substr(raw_record_id, 20, 1) GLOB '[89ab]'
    ),
    client_id TEXT NOT NULL,
    message_id TEXT NOT NULL CHECK (length(message_id) BETWEEN 1 AND 128),
    environment_id TEXT NOT NULL REFERENCES environments (environment_id),
    source_id TEXT NOT NULL,
    binding_id TEXT NOT NULL,
    external_source_id TEXT NOT NULL CHECK (length(external_source_id) BETWEEN 1 AND 128),
    contract_version TEXT NOT NULL CHECK (contract_version = '1.0'),
    content_type TEXT NOT NULL CHECK (length(content_type) BETWEEN 1 AND 256),
    log_type_hint TEXT CHECK (length(log_type_hint) <= 128),
    payload_encoding TEXT NOT NULL CHECK (payload_encoding = 'base64'),
    raw_payload BLOB NOT NULL,
    payload_size_bytes INTEGER NOT NULL CHECK (
        payload_size_bytes BETWEEN 1 AND 524288 AND payload_size_bytes = length(raw_payload)
    ),
    payload_sha256 TEXT NOT NULL CHECK (length(payload_sha256) = 64 AND payload_sha256 NOT GLOB '*[^0-9a-f]*'),
    credential_id TEXT NOT NULL,
    producer_hint TEXT CHECK (length(producer_hint) <= 128),
    source_type_hint TEXT CHECK (length(source_type_hint) <= 128),
    source_config TEXT NOT NULL CHECK (
        length(CAST(source_config AS BLOB)) <= 65536
        AND CASE WHEN json_valid(source_config) THEN json_type(source_config) = 'object' ELSE 0 END
    ),
    received_at TEXT NOT NULL CHECK (
        length(received_at) = 27 AND substr(received_at, 20, 1) = '.' AND substr(received_at, 27, 1) = 'Z'
        AND substr(received_at, 21, 6) NOT GLOB '*[^0-9]*'
        AND strftime('%Y-%m-%dT%H:%M:%S', substr(received_at, 1, 19)) IS substr(received_at, 1, 19)
    ),
    authorized_at TEXT NOT NULL CHECK (
        length(authorized_at) = 27 AND substr(authorized_at, 20, 1) = '.' AND substr(authorized_at, 27, 1) = 'Z'
        AND substr(authorized_at, 21, 6) NOT GLOB '*[^0-9]*'
        AND strftime('%Y-%m-%dT%H:%M:%S', substr(authorized_at, 1, 19)) IS substr(authorized_at, 1, 19)
    ),
    archived_at TEXT NOT NULL CHECK (
        length(archived_at) = 27 AND substr(archived_at, 20, 1) = '.' AND substr(archived_at, 27, 1) = 'Z'
        AND substr(archived_at, 21, 6) NOT GLOB '*[^0-9]*'
        AND strftime('%Y-%m-%dT%H:%M:%S', substr(archived_at, 1, 19)) IS substr(archived_at, 1, 19)
    ),
    time_context TEXT CHECK (
        time_context IS NULL OR (json_valid(time_context) AND json_type(time_context) = 'object')
    ),
    UNIQUE (client_id, message_id),
    FOREIGN KEY (client_id, environment_id) REFERENCES ingestion_clients (client_id, environment_id),
    FOREIGN KEY (source_id, environment_id) REFERENCES data_sources (source_id, environment_id),
    FOREIGN KEY (binding_id, environment_id, client_id, source_id, external_source_id)
        REFERENCES source_bindings (binding_id, environment_id, client_id, source_id, external_source_id),
    FOREIGN KEY (credential_id, client_id) REFERENCES client_credentials (credential_id, client_id)
) STRICT;

INSERT INTO raw_records_new SELECT * FROM raw_records;
INSERT INTO _m009_guard SELECT (SELECT count(*) FROM raw_records_new) = (SELECT count(*) FROM raw_records);
CREATE TEMP TABLE _m009_raw_quarantine AS SELECT * FROM main.raw_quarantine;
CREATE TEMP TABLE _m009_raw_delivery_receipts AS SELECT * FROM main.raw_delivery_receipts;
CREATE TEMP TABLE _m009_raw_processing_state AS SELECT * FROM main.raw_processing_state;
CREATE TEMP TABLE _m009_normalized_event_raw_refs AS SELECT * FROM main.normalized_event_raw_refs;
DROP TRIGGER raw_records_no_update;
DROP TRIGGER raw_records_no_delete;
DROP TRIGGER raw_delivery_receipts_no_update;
DROP TRIGGER raw_delivery_receipts_no_delete;
DROP TRIGGER raw_quarantine_no_update;
DROP TRIGGER raw_quarantine_no_delete;
DELETE FROM main.raw_quarantine;
DELETE FROM main.raw_delivery_receipts;
DELETE FROM main.raw_processing_state;
DELETE FROM main.normalized_event_raw_refs;
DROP TABLE raw_records;
ALTER TABLE raw_records_new RENAME TO raw_records;
INSERT INTO main.normalized_event_raw_refs SELECT * FROM temp._m009_normalized_event_raw_refs;
INSERT INTO _m009_guard SELECT (SELECT count(*) FROM main.normalized_event_raw_refs) = (SELECT count(*) FROM temp._m009_normalized_event_raw_refs);
DROP TABLE temp._m009_normalized_event_raw_refs;
INSERT INTO main.raw_processing_state SELECT * FROM temp._m009_raw_processing_state;
INSERT INTO _m009_guard SELECT (SELECT count(*) FROM main.raw_processing_state) = (SELECT count(*) FROM temp._m009_raw_processing_state);
DROP TABLE temp._m009_raw_processing_state;
INSERT INTO main.raw_delivery_receipts SELECT * FROM temp._m009_raw_delivery_receipts;
INSERT INTO _m009_guard SELECT (SELECT count(*) FROM main.raw_delivery_receipts) = (SELECT count(*) FROM temp._m009_raw_delivery_receipts);
DROP TABLE temp._m009_raw_delivery_receipts;
INSERT INTO main.raw_quarantine SELECT * FROM temp._m009_raw_quarantine;
INSERT INTO _m009_guard SELECT (SELECT count(*) FROM main.raw_quarantine) = (SELECT count(*) FROM temp._m009_raw_quarantine);
DROP TABLE temp._m009_raw_quarantine;
CREATE TRIGGER raw_records_no_update
BEFORE UPDATE ON raw_records
BEGIN
    SELECT RAISE(ABORT, 'raw evidence is immutable');
END;

CREATE TRIGGER raw_records_no_delete
BEFORE DELETE ON raw_records
BEGIN
    SELECT RAISE(ABORT, 'raw evidence is immutable');
END;

CREATE TRIGGER raw_delivery_receipts_no_update
BEFORE UPDATE ON raw_delivery_receipts
BEGIN
    SELECT RAISE(ABORT, 'raw evidence is immutable');
END;

CREATE TRIGGER raw_delivery_receipts_no_delete
BEFORE DELETE ON raw_delivery_receipts
BEGIN
    SELECT RAISE(ABORT, 'raw evidence is immutable');
END;

CREATE TRIGGER raw_quarantine_no_update
BEFORE UPDATE ON raw_quarantine
BEGIN
    SELECT RAISE(ABORT, 'raw evidence is immutable');
END;

CREATE TRIGGER raw_quarantine_no_delete
BEFORE DELETE ON raw_quarantine
BEGIN
    SELECT RAISE(ABORT, 'raw evidence is immutable');
END;
DROP TABLE temp._m009_guard;
