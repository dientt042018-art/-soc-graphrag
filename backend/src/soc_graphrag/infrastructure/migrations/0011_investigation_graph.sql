CREATE TABLE investigation_graph (
    id TEXT PRIMARY KEY,
    owner TEXT NOT NULL,
    target_id TEXT NOT NULL,
    environment_id TEXT NOT NULL,
    title TEXT NOT NULL CHECK(length(title) BETWEEN 1 AND 120),
    revision INTEGER NOT NULL CHECK(revision >= 1),
    created_ms INTEGER NOT NULL,
    updated_ms INTEGER NOT NULL,
    document TEXT NOT NULL CHECK(length(CAST(document AS BLOB)) <= 1048576 AND json_valid(document))
) STRICT;
CREATE INDEX investigation_graph_owner ON investigation_graph(owner, target_id, environment_id, updated_ms DESC, id);
CREATE TABLE investigation_mutation (
    graph_id TEXT NOT NULL REFERENCES investigation_graph(id) ON DELETE CASCADE,
    id TEXT NOT NULL,
    fingerprint TEXT NOT NULL,
    revision INTEGER NOT NULL,
    PRIMARY KEY(graph_id, id)
) STRICT;
