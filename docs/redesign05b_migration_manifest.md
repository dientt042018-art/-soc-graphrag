# REDESIGN.05B — Migration manifest

This is a migration sequence, with zero LOC deleted. The existing public path remains the reference for parity. Archive access and KG integrity are part of both scopes.

| File / runtime symbol | Disposition | Current caller → required migration | Verification gate |
|---|---|---|---|
| api/graphrag.py · query, build_request, workspace_runtime, workspace_settings | KEEP | Workspace frontend → same public local-origin and cloud gates | Workspace public API suite |
| api/graphrag.py · workspace_result | REPLACE | Legacy query handler → experimental Workspace serializer after release | Tables, coverage, graph, citations, partial and clarification parity |
| modules/graphrag/service.py · GraphRAGService | DELETE after migration | Workspace service_factory and GraphRAGRuntime.live_service → integrated coordinator | Full live benchmark and security acceptance |
| modules/graphrag/runtime.py · open_runtime, GraphRAGRuntime.evidence | KEEP | Workspace and live service → verified runtime shared by both paths | SQLite target binding, marker and ACK verification |
| modules/graphrag/query_models.py · Objective, Interpretation, validation models | REPLACE | Legacy QU, Investigation, Planner and validator → existing B/R1 contracts | Semantic and dependency checks |
| modules/graphrag/query_models.py · Mode, TimeWindow, TrustedContext | KEEP | Workspace API and ContextCatalog → retain selector validation | Authority and time bounds |
| modules/graphrag/query_understanding.py, prompts.py, validator.py | DELETE after migration | Legacy GraphRAGService and Investigation → experimental QU B | Original rubric and provider error contracts |
| modules/graph_retrieval/service.py · RetrievalService | DELETE after migration | Legacy GraphRAGService and InvestigationOrchestrator → existing R1 execution | Direct and composed retrieval, supplementary ablation |
| modules/graph_retrieval/planner.py · RetrievalPlanner | DELETE after migration | RetrievalService and Investigation objective_builder → R1 operation list | Dependencies and coverage |
| modules/graph_retrieval/executor.py · RetrievalExecutor | DELETE after migration | RetrievalService → R1 dispatch | Budgets, errors, multi-hop, independent evidence |
| modules/graph_retrieval/validator.py, assembler.py · EvidenceAssembler | DELETE only once last legacy callers are replaced | Executor/Planner → retain equivalent inline R1 integrity and projection | Duplicate edge, null scope and tampering fixtures |
| modules/graph_retrieval/graph.py · GraphQueryService | KEEP | R1, Graph Explorer, legacy retrieval → same verified graph primitives | Source, scope, time, exact aggregate and path security |
| modules/graph_retrieval/inspector.py, retrieval.py, storage.py · EvidenceInspector, EvidenceRetrievalService, EvidenceDataAccess | KEEP | Graph Explorer and Workspace archive endpoint → shared verifier/store | Pinned canonical ID, digest, bytes, permission |
| modules/investigation/service.py · InvestigationOrchestrator and objective_builder.py | DELETE after migration | Legacy GraphRAGService → coordinator, with supplementary opt-in | A/B live and no unwanted broadening |
| modules/response_generation/service.py, models.py | REPLACE | Legacy GraphRAGService and workspace_result → integrated projection and serializer | Frozen response, semantic citation support and live quality |
| modules/knowledge_graph/runtime_retrieval_v21.py, retrieval_v21.py, retrieval_rules_v21.py | KEEP | GraphQueryService and R1 → shared guarded read and canonical correlation | Exact ID, result bounds, integrity |
| experimental_graphrag package | MOVE after gates | Experimental Workspace → owned GraphRAG package only after production approval | All integrated gates |
| infrastructure/llm.py, infrastructure/sqlite.py, KG sync, mapping and projection verification | KEEP | Both paths and downstream KG consumers | Cancellation, provider handling, ACK, immutable verification |

The previous 9,799 legacy and 2,233 experimental subtotals excluded the same shared infrastructure, but do not represent an equivalent capability set. Archive code is shared through the same Inspector/Storage implementation and must appear in both ledgers. No nominal total can close the remaining differences in full-path authorization, live semantic quality, and optional synthesis. The table identifies concrete migration boundaries and test conditions, rather than summing uncalled parts of shared files or claiming removal.
