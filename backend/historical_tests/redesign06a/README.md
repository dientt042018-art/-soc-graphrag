# Historical GraphRAG tests

These 24 modules are byte-for-byte copies from checkpoint
`53e494bd2848479044b81e304eb8c06312dedf15`. They exercise the removed
Objective, Planner, Executor and investigation implementations.
They are outside `backend/tests` and are excluded from default discovery.

To reproduce, use a separate worktree at that checkpoint, install its
`backend/uv.lock` dependencies and run its original test paths there.
Live provider tests require separate approval. Do not run these copies against
the migrated runtime. See `docs/redesign06b_test_migration.md` for the
responsibility mapping.
