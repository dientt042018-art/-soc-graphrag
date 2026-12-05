-- Composite keys preserve the exact Registry attribution without duplicating Registry rows.
CREATE UNIQUE INDEX raw_binding_attribution_key ON source_bindings (
    binding_id, environment_id, client_id, source_id, external_source_id
);
CREATE UNIQUE INDEX raw_credential_owner_key ON client_credentials (credential_id, client_id);

CREATE TABLE raw_records (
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
        payload_size_bytes BETWEEN 1 AND 262144 AND payload_size_bytes = length(raw_payload)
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
    UNIQUE (client_id, message_id),
    FOREIGN KEY (client_id, environment_id) REFERENCES ingestion_clients (client_id, environment_id),
    FOREIGN KEY (source_id, environment_id) REFERENCES data_sources (source_id, environment_id),
    FOREIGN KEY (binding_id, environment_id, client_id, source_id, external_source_id)
        REFERENCES source_bindings (binding_id, environment_id, client_id, source_id, external_source_id),
    FOREIGN KEY (credential_id, client_id) REFERENCES client_credentials (credential_id, client_id)
) STRICT;

CREATE TABLE raw_delivery_receipts (
    receipt_id TEXT PRIMARY KEY NOT NULL CHECK (
        length(receipt_id) = 36 AND length(replace(receipt_id, '-', '')) = 32
        AND replace(receipt_id, '-', '') NOT GLOB '*[^0-9a-f]*'
        AND substr(receipt_id, 9, 1) = '-' AND substr(receipt_id, 14, 1) = '-'
        AND substr(receipt_id, 19, 1) = '-' AND substr(receipt_id, 24, 1) = '-'
        AND substr(receipt_id, 15, 1) = '4' AND substr(receipt_id, 20, 1) GLOB '[89ab]'
    ),
    cluster_id TEXT NOT NULL CHECK (length(cluster_id) BETWEEN 1 AND 256),
    topic_incarnation TEXT NOT NULL CHECK (length(topic_incarnation) BETWEEN 1 AND 256),
    topic TEXT NOT NULL CHECK (length(topic) BETWEEN 1 AND 249),
    partition_id INTEGER NOT NULL CHECK (partition_id BETWEEN 0 AND 2147483647),
    record_offset INTEGER NOT NULL CHECK (record_offset >= 0),
    raw_record_id TEXT REFERENCES raw_records (raw_record_id),
    outcome TEXT NOT NULL CHECK (outcome IN ('ARCHIVED', 'DUPLICATE', 'QUARANTINED')),
    fingerprint TEXT NOT NULL CHECK (length(fingerprint) = 64 AND fingerprint NOT GLOB '*[^0-9a-f]*'),
    value_sha256 TEXT CHECK (length(value_sha256) = 64 AND value_sha256 NOT GLOB '*[^0-9a-f]*'),
    receipt_metadata TEXT CHECK (
        receipt_metadata IS NULL OR
        CASE WHEN json_valid(receipt_metadata) THEN json_type(receipt_metadata) = 'object' ELSE 0 END
    ),
    processed_at TEXT NOT NULL CHECK (
        length(processed_at) = 27 AND substr(processed_at, 20, 1) = '.' AND substr(processed_at, 27, 1) = 'Z'
        AND substr(processed_at, 21, 6) NOT GLOB '*[^0-9]*'
        AND strftime('%Y-%m-%dT%H:%M:%S', substr(processed_at, 1, 19)) IS substr(processed_at, 1, 19)
    ),
    CHECK (outcome = 'QUARANTINED' OR (
        raw_record_id IS NOT NULL AND receipt_metadata IS NOT NULL AND value_sha256 IS NOT NULL
    )),
    UNIQUE (cluster_id, topic_incarnation, topic, partition_id, record_offset),
    UNIQUE (receipt_id, outcome)
) STRICT;

CREATE TABLE raw_quarantine (
    quarantine_id TEXT PRIMARY KEY NOT NULL CHECK (
        length(quarantine_id) = 36 AND length(replace(quarantine_id, '-', '')) = 32
        AND replace(quarantine_id, '-', '') NOT GLOB '*[^0-9a-f]*'
        AND substr(quarantine_id, 9, 1) = '-' AND substr(quarantine_id, 14, 1) = '-'
        AND substr(quarantine_id, 19, 1) = '-' AND substr(quarantine_id, 24, 1) = '-'
        AND substr(quarantine_id, 15, 1) = '4' AND substr(quarantine_id, 20, 1) GLOB '[89ab]'
    ),
    receipt_id TEXT NOT NULL UNIQUE,
    receipt_outcome TEXT NOT NULL DEFAULT 'QUARANTINED' CHECK (receipt_outcome = 'QUARANTINED'),
    reason_code TEXT NOT NULL CHECK (reason_code IN (
        'MALFORMED_ENVELOPE', 'INVALID_SOURCE_CONTEXT', 'INVALID_PARTITION_KEY', 'MESSAGE_ID_CONFLICT'
    )),
    existing_raw_record_id TEXT REFERENCES raw_records (raw_record_id),
    value_bytes BLOB,
    key_bytes BLOB,
    headers_json TEXT CHECK (
        headers_json IS NULL OR CASE WHEN json_valid(headers_json) THEN json_type(headers_json) = 'array' ELSE 0 END
    ),
    quarantined_at TEXT NOT NULL CHECK (
        length(quarantined_at) = 27 AND substr(quarantined_at, 20, 1) = '.' AND substr(quarantined_at, 27, 1) = 'Z'
        AND substr(quarantined_at, 21, 6) NOT GLOB '*[^0-9]*'
        AND strftime('%Y-%m-%dT%H:%M:%S', substr(quarantined_at, 1, 19)) IS substr(quarantined_at, 1, 19)
    ),
    CHECK ((reason_code = 'MESSAGE_ID_CONFLICT') = (existing_raw_record_id IS NOT NULL)),
    FOREIGN KEY (receipt_id, receipt_outcome) REFERENCES raw_delivery_receipts (receipt_id, outcome)
) STRICT;

CREATE TABLE raw_processing_state (
    raw_record_id TEXT PRIMARY KEY NOT NULL REFERENCES raw_records (raw_record_id),
    status TEXT NOT NULL DEFAULT 'PENDING' CHECK (status = 'PENDING'),
    created_at TEXT NOT NULL CHECK (
        length(created_at) = 27 AND substr(created_at, 20, 1) = '.' AND substr(created_at, 27, 1) = 'Z'
        AND substr(created_at, 21, 6) NOT GLOB '*[^0-9]*'
        AND strftime('%Y-%m-%dT%H:%M:%S', substr(created_at, 1, 19)) IS substr(created_at, 1, 19)
    ),
    updated_at TEXT NOT NULL CHECK (
        length(updated_at) = 27 AND substr(updated_at, 20, 1) = '.' AND substr(updated_at, 27, 1) = 'Z'
        AND substr(updated_at, 21, 6) NOT GLOB '*[^0-9]*'
        AND strftime('%Y-%m-%dT%H:%M:%S', substr(updated_at, 1, 19)) IS substr(updated_at, 1, 19)
    ),
    CHECK (updated_at >= created_at)
) STRICT;

CREATE INDEX raw_receipts_by_record ON raw_delivery_receipts (raw_record_id, processed_at, receipt_id);
CREATE UNIQUE INDEX raw_first_receipt ON raw_delivery_receipts (raw_record_id) WHERE outcome = 'ARCHIVED';
CREATE INDEX raw_processing_by_status ON raw_processing_state (status, created_at, raw_record_id);

CREATE TRIGGER raw_quarantine_receipt_link
BEFORE INSERT ON raw_quarantine
WHEN NEW.existing_raw_record_id IS NOT (
    SELECT raw_record_id FROM raw_delivery_receipts WHERE receipt_id = NEW.receipt_id
)
BEGIN
    SELECT RAISE(ABORT, 'quarantine and receipt must reference the same raw record');
END;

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
