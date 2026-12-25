"""GraphRAG orchestration and query contracts."""

__all__ = ["GraphRAGRequest", "GraphRAGResult", "GraphRAGService", "open_runtime"]


def __getattr__(name: str):
    # Shared query models must load without importing the GraphRAG runtime.
    if name in ("GraphRAGRequest", "GraphRAGResult"):
        from . import models

        return getattr(models, name)
    if name == "GraphRAGService":
        from .service import GraphRAGService

        return GraphRAGService
    if name == "open_runtime":
        from .runtime import open_runtime

        return open_runtime
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
