CREATE TABLE workspace_evidence_manifest (
    id TEXT PRIMARY KEY,
    expires_ms INTEGER NOT NULL,
    document TEXT NOT NULL CHECK(length(CAST(document AS BLOB)) <= 524288 AND json_valid(document))
) STRICT;
CREATE INDEX workspace_evidence_expiry ON workspace_evidence_manifest(expires_ms);
CREATE TABLE investigation_import (
    graph_id TEXT NOT NULL REFERENCES investigation_graph(id) ON DELETE CASCADE,
    id TEXT NOT NULL,
    expires_ms INTEGER NOT NULL,
    document TEXT NOT NULL CHECK(length(CAST(document AS BLOB)) <= 524288 AND json_valid(document)),
    PRIMARY KEY(graph_id,id)
) STRICT;
