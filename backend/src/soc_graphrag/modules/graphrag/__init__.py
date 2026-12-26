from .models import GraphRAGRequest

__all__ = ["GraphRAGRequest", "open_runtime"]


def __getattr__(name):
    if name == "open_runtime":
        from .runtime import open_runtime

        return open_runtime
    raise AttributeError(name)
