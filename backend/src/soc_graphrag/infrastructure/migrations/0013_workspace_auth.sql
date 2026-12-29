CREATE TABLE auth_user (
    id TEXT PRIMARY KEY,
    username TEXT NOT NULL UNIQUE CHECK(length(username) BETWEEN 3 AND 64 AND username=lower(username)),
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL CHECK(role IN ('admin','soc_analyst')),
    active INTEGER NOT NULL CHECK(active IN (0,1)),
    created_ms INTEGER NOT NULL,
    updated_ms INTEGER NOT NULL
) STRICT;

CREATE TABLE auth_session (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES auth_user(id),
    csrf TEXT NOT NULL,
    created_ms INTEGER NOT NULL,
    expires_ms INTEGER NOT NULL,
    idle_until_ms INTEGER NOT NULL,
    revoked_ms INTEGER
) STRICT;
CREATE INDEX auth_session_user ON auth_session(user_id);

ALTER TABLE investigation_graph ADD COLUMN owner_user_id TEXT REFERENCES auth_user(id);
CREATE INDEX investigation_graph_user ON investigation_graph(owner_user_id,owner,target_id,environment_id,updated_ms DESC,id);

ALTER TABLE workspace_evidence_manifest ADD COLUMN user_id TEXT REFERENCES auth_user(id);
ALTER TABLE workspace_evidence_manifest ADD COLUMN session_id TEXT REFERENCES auth_session(id);
ALTER TABLE investigation_import ADD COLUMN user_id TEXT REFERENCES auth_user(id);
ALTER TABLE investigation_import ADD COLUMN session_id TEXT REFERENCES auth_session(id);
DELETE FROM investigation_import;
DELETE FROM workspace_evidence_manifest;
