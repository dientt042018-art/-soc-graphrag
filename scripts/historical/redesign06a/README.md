# Historical verification scripts

These scripts target the removed INT.10 GraphRAG implementation. Run their
original paths in a separate checkout of `53e494b` with its pinned
dependencies. Some scripts require explicit live-provider approval.

Current Workspace checks live in `backend/tests/test_graphrag_*.py`.
The isolated Neo4j suite requires the explicit
`SOC_TEST_ISOLATED_NEO4J=1` opt-in and a local Neo4j image.

Other untracked REDESIGN.02–04 research scripts remain historical working
files. They may reference removed contracts and should be run only against
their original checkpoint. They are excluded from pytest discovery.
