"""FastAPI route modules for the shared Workspace application."""


def __getattr__(name):
    # Preserve imports from the previous package entry point without creating a second app.
    if name in {"app", "create_app", "run"}:
        from soc_graphrag import main

        return getattr(main, name)
    raise AttributeError(name)
