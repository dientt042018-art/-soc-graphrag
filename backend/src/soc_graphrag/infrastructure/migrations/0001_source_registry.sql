CREATE TABLE environments (
    environment_id TEXT PRIMARY KEY NOT NULL,
    name TEXT NOT NULL CHECK(length(trim(name, char(9, 10, 11, 12, 13, 32))) > 0),
    description TEXT,
    status TEXT NOT NULL CHECK(status IN ('ACTIVE', 'DISABLED')),
    created_at TEXT NOT NULL CHECK(strftime('%Y-%m-%dT%H:%M:%fZ', created_at) IS created_at),
    updated_at TEXT NOT NULL CHECK(strftime('%Y-%m-%dT%H:%M:%fZ', updated_at) IS updated_at)
);

CREATE TABLE ingestion_clients (
    client_id TEXT PRIMARY KEY NOT NULL,
    environment_id TEXT NOT NULL REFERENCES environments (environment_id),
    name TEXT NOT NULL CHECK(length(trim(name, char(9, 10, 11, 12, 13, 32))) > 0),
    client_type TEXT NOT NULL CHECK(length(trim(client_type, char(9, 10, 11, 12, 13, 32))) > 0),
    status TEXT NOT NULL CHECK(status IN ('ACTIVE', 'DISABLED')),
    created_at TEXT NOT NULL CHECK(strftime('%Y-%m-%dT%H:%M:%fZ', created_at) IS created_at),
    updated_at TEXT NOT NULL CHECK(strftime('%Y-%m-%dT%H:%M:%fZ', updated_at) IS updated_at),
    UNIQUE (client_id, environment_id)
);

CREATE TABLE data_sources (
    source_id TEXT PRIMARY KEY NOT NULL,
    environment_id TEXT NOT NULL REFERENCES environments (environment_id),
    name TEXT NOT NULL CHECK(length(trim(name, char(9, 10, 11, 12, 13, 32))) > 0),
    source_type_hint TEXT,
    producer_hint TEXT,
    source_config_json TEXT NOT NULL DEFAULT '{}' CHECK (
        CASE WHEN json_valid(source_config_json) THEN json_type(source_config_json) = 'object' ELSE 0 END
    ),
    status TEXT NOT NULL CHECK(status IN ('ACTIVE', 'DISABLED')),
    created_at TEXT NOT NULL CHECK(strftime('%Y-%m-%dT%H:%M:%fZ', created_at) IS created_at),
    updated_at TEXT NOT NULL CHECK(strftime('%Y-%m-%dT%H:%M:%fZ', updated_at) IS updated_at),
    UNIQUE (source_id, environment_id)
);

CREATE TABLE source_bindings (
    binding_id TEXT PRIMARY KEY NOT NULL,
    environment_id TEXT NOT NULL,
    client_id TEXT NOT NULL,
    source_id TEXT NOT NULL,
    external_source_id TEXT NOT NULL CHECK(length(trim(external_source_id, char(9, 10, 11, 12, 13, 32))) > 0),
    status TEXT NOT NULL CHECK(status IN ('ACTIVE', 'DISABLED')),
    created_at TEXT NOT NULL CHECK(strftime('%Y-%m-%dT%H:%M:%fZ', created_at) IS created_at),
    updated_at TEXT NOT NULL CHECK(strftime('%Y-%m-%dT%H:%M:%fZ', updated_at) IS updated_at),
    UNIQUE (client_id, external_source_id),
    FOREIGN KEY (client_id, environment_id) REFERENCES ingestion_clients (client_id, environment_id),
    FOREIGN KEY (source_id, environment_id) REFERENCES data_sources (source_id, environment_id)
);

CREATE TABLE client_credentials (
    credential_id TEXT PRIMARY KEY NOT NULL,
    client_id TEXT NOT NULL REFERENCES ingestion_clients (client_id),
    secret_digest TEXT NOT NULL CHECK(length(trim(secret_digest, char(9, 10, 11, 12, 13, 32))) > 0),
    status TEXT NOT NULL CHECK(status IN ('ACTIVE', 'REVOKED')),
    created_at TEXT NOT NULL CHECK(strftime('%Y-%m-%dT%H:%M:%fZ', created_at) IS created_at),
    expires_at TEXT CHECK(expires_at IS NULL OR strftime('%Y-%m-%dT%H:%M:%fZ', expires_at) IS expires_at),
    revoked_at TEXT CHECK(revoked_at IS NULL OR strftime('%Y-%m-%dT%H:%M:%fZ', revoked_at) IS revoked_at)
);

CREATE INDEX ingestion_clients_by_environment ON ingestion_clients (environment_id);
CREATE INDEX data_sources_by_environment ON data_sources (environment_id, source_id);
CREATE INDEX source_bindings_by_client_environment ON source_bindings (client_id, environment_id);
CREATE INDEX source_bindings_by_source_environment ON source_bindings (source_id, environment_id);
CREATE INDEX client_credentials_by_client ON client_credentials (client_id);
