"""Real SQLite sessions for boundary fixtures without invoking external providers."""

from functools import lru_cache
from types import SimpleNamespace

from fastapi.testclient import TestClient

from soc_graphrag.core.config import Settings
from soc_graphrag.infrastructure.migrations import apply_migrations
from soc_graphrag.modules.auth.models import principal_context
from soc_graphrag.modules.auth.repository import AuthRepository
from soc_graphrag.modules.auth.service import COOKIE, AuthService, password_hash

PASSWORD = "fixture-only workspace passphrase"


@lru_cache(maxsize=1)
def hashed():
    return password_hash(PASSWORD)


def prepare(database):
    with database.connect(immediate=True) as connection:
        apply_migrations(connection)
    repo = AuthRepository(database)
    if not repo.credentials("fixture-admin"):
        repo.create("fixture-admin", hashed(), "admin")
    return AuthService(repo, Settings(_env_file=None))


def with_session(client, service, username="fixture-admin"):
    principal, cookie = service.login(username, PASSWORD, None, "127.0.0.1")
    client.headers.update(
        {"origin": str(client.base_url).rstrip("/"), "x-csrf-token": principal.csrf}
    )
    client.cookies.set(COOKIE, cookie)
    client.fixture_principal = principal
    return client


def workspace_client(app, database, *, peer="127.0.0.1", signed=True):
    app.state.auth_service = prepare(database)
    if not getattr(app.state, "infrastructure", None):
        app.state.infrastructure = SimpleNamespace(sqlite=database)
    client = TestClient(app, base_url="http://127.0.0.1:8000", client=(peer, 31000))
    return with_session(client, app.state.auth_service) if signed else client


def read_document(repo, graph_id, principal):
    context = principal_context.set(principal)
    try:
        return repo.get(graph_id)
    finally:
        principal_context.reset(context)
