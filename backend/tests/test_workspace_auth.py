"""AUTH.01 integration tests against the real local HTTP and SQLite boundaries."""

import sys
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from types import SimpleNamespace
from uuid import uuid4

import pytest
from auth_test_support import PASSWORD, workspace_client
from fastapi.testclient import TestClient
from test_investigation_graph import mutation, new

from soc_graphrag.api.graph_explorer import create_app as explorer_app
from soc_graphrag.core.config import Settings
from soc_graphrag.infrastructure.migrations import MIGRATIONS_DIR, apply_migrations
from soc_graphrag.infrastructure.sqlite import SQLiteDatabase
from soc_graphrag.main import create_app
from soc_graphrag.modules.auth.cli import main as auth_cli
from soc_graphrag.modules.auth.service import COOKIE
from soc_graphrag.modules.investigation_graph.repository import Repository
from soc_graphrag.modules.investigation_graph.service import InvestigationService

ORIGIN = "http://127.0.0.1:8000"
EXPLORER = "http://127.0.0.1:8010"
AUTH = "/api/v1/auth"
USERS = "/api/v1/users"
GRAPHS = "/api/explorer/investigations"


def login(client, username, password=PASSWORD):
    return client.post(
        AUTH + "/login",
        json={"username": username, "password": password},
        headers={"origin": ORIGIN},
    )


def http(app, origin=ORIGIN):
    return TestClient(
        app, base_url=origin, client=("127.0.0.1", 31000), headers={"origin": origin}
    )


def sign_in(client, username):
    response = login(client, username)
    assert response.status_code == 200, response.text
    profile = response.json()
    client.headers["x-csrf-token"] = profile["csrf_token"]
    return profile, response


def account(admin, username, role="soc_analyst", status=201):
    response = admin.post(
        USERS, json={"username": username, "password": PASSWORD, "role": role}
    )
    assert response.status_code == status, response.text
    return response.json()


@pytest.fixture
def boundary(tmp_path):
    database = SQLiteDatabase(tmp_path / "workspace.db")
    app = create_app(Settings(_env_file=None))
    workspace_client(app, database, signed=False)
    repository = Repository(database, uuid4(), uuid4())
    admin = http(app)
    sign_in(admin, "fixture-admin")
    a, b = account(admin, "analyst-a"), account(admin, "analyst-b")
    return app, repository, admin, a, b


def explorer(repository, workspace=None, reader=None):
    def unavailable():
        raise RuntimeError("fixture has no graph reader")

    app = explorer_app(
        unavailable,
        port=8010,
        investigations=InvestigationService(repository, reader or unavailable),
    )
    client = http(app, EXPLORER)
    if workspace:
        client.cookies.update(workspace.cookies)
        client.headers["x-csrf-token"] = workspace.headers["x-csrf-token"]
    return client


@pytest.mark.parametrize(
    "length,accepted", [(7, False), (8, True), (128, True), (129, False)]
)
def test_create_account_password_length(boundary, length, accepted):
    app, store, admin, _, _ = boundary
    password = " " + "🔒" * (length - 2) + " "
    response = admin.post(
        USERS,
        json={"username": "length-test", "password": password, "role": "soc_analyst"},
    )
    assert response.status_code == (201 if accepted else 422)
    with store.database.read_only() as db:
        account_created = db.execute(
            "SELECT 1 FROM auth_user WHERE username='length-test'"
        ).fetchone()
    assert bool(account_created) == accepted
    if accepted:
        client = http(app)
        assert login(client, "length-test", password).status_code == 200
        assert login(client, "length-test", password[:-1]).status_code == 401
        if length == 128:
            assert login(client, "length-test", password + "x").status_code == 422


@pytest.mark.parametrize(
    "length,accepted", [(7, False), (8, True), (128, True), (129, False)]
)
def test_bootstrap_password_length(tmp_path, monkeypatch, capsys, length, accepted):
    database = SQLiteDatabase(tmp_path / "bootstrap.sqlite3")
    with database.connect(immediate=True) as db:
        apply_migrations(db)
    monkeypatch.setenv("SOC_SQLITE_PATH", str(database.path))
    monkeypatch.setattr(
        sys, "argv", ["auth", "bootstrap-admin", "--username", "length-admin"]
    )
    monkeypatch.setattr(sys, "stdin", SimpleNamespace(isatty=lambda: True))
    monkeypatch.setattr("getpass.getpass", lambda _: "a" * length)
    if accepted:
        auth_cli()
        assert "Administrator created" in capsys.readouterr().out
    else:
        with pytest.raises(SystemExit) as failure:
            auth_cli()
        assert failure.value.code == 1
        assert "8–128 characters" in capsys.readouterr().err
    with database.read_only() as db:
        assert db.execute("SELECT count(*) FROM auth_user").fetchone() == (
            int(accepted),
        )


def test_login_csrf_roles_and_shared_graph_ownership(boundary):
    app, store, admin, a, _ = boundary
    alice, bob = http(app), http(app)
    assert alice.get(AUTH + "/me").status_code == 401
    assert explorer(store).get(GRAPHS).status_code == 401
    assert (
        alice.post(
            AUTH + "/login",
            json={"username": "analyst-a", "password": PASSWORD},
            headers={"origin": "https://example.invalid"},
        ).status_code
        == 403
    )
    assert login(alice, "analyst-a", "bad password").status_code == 401
    identity, response = sign_in(alice, "analyst-a")
    cookie = response.headers["set-cookie"]
    assert (
        "HttpOnly" in cookie and "SameSite=strict" in cookie and "Domain=" not in cookie
    )
    assert identity["id"] == a["id"]
    assert alice.cookies[COOKIE] not in response.text and PASSWORD not in response.text
    assert alice.get(USERS).status_code == 403
    account(alice, "forbidden", status=403)
    assert "forbidden" not in admin.get(USERS).text
    account(admin, "analyst-a", status=409)
    account(admin, "unknown-role", "custom", 422)
    assert PASSWORD not in admin.get(USERS).text

    alice_graph = explorer(store, alice)
    assert (
        alice_graph.post(
            GRAPHS,
            json={"id": str(uuid4()), "title": "Denied"},
            headers={"x-csrf-token": "wrong"},
        ).status_code
        == 403
    )
    path = new(alice_graph)
    assert (
        alice_graph.patch(path, json=mutation(1, title="Saved by A")).status_code == 200
    )
    sign_in(bob, "analyst-b")
    for other in (explorer(store, bob), explorer(store, admin)):
        assert other.get(GRAPHS).json() == []
        assert (
            other.get(path).status_code
            == other.get(path + "/resolve").status_code
            == 404
        )
        assert other.patch(path, json=mutation(2, title="Denied")).status_code == 404
        assert (
            other.post(path + "/delete", json={"expected_revision": 2}).status_code
            == 404
        )
        assert (
            other.post(
                path + "/import",
                json={
                    "response_id": str(uuid4()),
                    "evidence": [{"stage": 1, "kind": "events", "key": "a" * 64}],
                },
            ).status_code
            == 404
        )

    assert (
        alice.post(AUTH + "/logout", json={}, headers={"x-csrf-token": ""}).status_code
        == 403
    )
    assert alice.post(AUTH + "/logout", json={}).status_code == 204
    assert alice_graph.get(path).status_code == 401
    sign_in(alice, "analyst-a")
    assert explorer(store, alice).get(path).json()["title"] == "Saved by A"


def test_expiry_lock_role_and_rate_limit(boundary):
    app, store, admin, a, b = boundary
    alice, bob = http(app), http(app)
    sign_in(alice, "analyst-a")
    sign_in(bob, "analyst-b")
    with store.database.connect(immediate=True) as db:
        db.execute(
            "UPDATE auth_session SET idle_until_ms=1 WHERE user_id=?", (a["id"],)
        )
    assert alice.get(AUTH + "/me").status_code == 401
    sign_in(alice, "analyst-a")
    with store.database.connect(immediate=True) as db:
        db.execute(
            "UPDATE auth_session SET expires_ms=created_ms+1 WHERE user_id=?",
            (a["id"],),
        )
    assert explorer(store, alice).get(GRAPHS).status_code == 401
    assert admin.patch(USERS + "/" + b["id"], json={"active": False}).status_code == 200
    assert bob.get(AUTH + "/me").status_code == 401
    assert login(bob, "analyst-b").status_code == 401
    assert admin.patch(USERS + "/" + b["id"], json={"active": True}).status_code == 200
    sign_in(bob, "analyst-b")
    assert admin.patch(USERS + "/" + b["id"], json={"role": "admin"}).status_code == 200
    assert bob.get(AUTH + "/me").status_code == 401
    sign_in(bob, "analyst-b")
    assert bob.get(USERS).status_code == 200
    for _ in range(8):
        assert login(alice, "bad-user", "incorrect").status_code == 401
    assert login(alice, "bad-user", "incorrect").status_code == 429


def test_last_admin_guard_concurrent(boundary):
    app, _, first, _, _ = boundary
    first_id = first.get(AUTH + "/me").json()["id"]
    assert (
        first.patch(USERS + "/" + first_id, json={"active": False}).status_code == 409
    )
    created = account(first, "other-admin", "admin")
    second = http(app)
    sign_in(second, "other-admin")
    with ThreadPoolExecutor(max_workers=2) as pool:
        operations = [(first, first_id), (second, created["id"])]
        results = list(
            pool.map(
                lambda entry: entry[0].patch(
                    USERS + "/" + entry[1], json={"active": False}
                ),
                operations,
            )
        )
    assert sorted(r.status_code for r in results) == [200, 409]


def test_save_in_flight_cannot_commit_after_logout(boundary):
    app, store, _, _, _ = boundary
    alice = http(app)
    sign_in(alice, "analyst-a")
    started, proceed = Event(), Event()

    def resolve(*_args):
        started.set()
        assert proceed.wait(8)
        return {"events": [], "entities": [], "relationships": []}

    graph = explorer(store, alice, lambda: SimpleNamespace(resolve_evidence=resolve))
    path = new(graph)
    with ThreadPoolExecutor() as pool:
        pending = pool.submit(
            graph.patch,
            path,
            json=mutation(1, nodes=[{"id": "a" * 64, "kind": "entity"}]),
        )
        try:
            assert started.wait(8)
            assert alice.post(AUTH + "/logout", json={}).status_code == 204
        finally:
            proceed.set()
        assert pending.result().status_code == 401
    sign_in(alice, "analyst-a")
    assert explorer(store, alice).get(path).json()["revision"] == 1


def test_migration_explicit_owner_mapping(tmp_path, monkeypatch, capsys):
    older = tmp_path / "old"
    older.mkdir()
    for source in sorted(MIGRATIONS_DIR.glob("*.sql"))[:12]:
        (older / source.name).write_bytes(source.read_bytes())
    database = SQLiteDatabase(tmp_path / "legacy.db")
    repository = Repository(database, uuid4(), uuid4())
    legacy, target, env = repository.context
    graph_id = str(uuid4())
    document = '{"nodes":{},"links":{},"notes":[],"workspace_origins":{}}'
    with database.connect(immediate=True) as db:
        assert apply_migrations(db, older) == tuple(range(1, 13))
        db.execute(
            "INSERT INTO investigation_graph VALUES (?,?,?,?,?,7,0,0,?)",
            (graph_id, legacy, target, env, "Legacy", document),
        )
        assert apply_migrations(db) == (13,)
        assert apply_migrations(db) == ()
    app = create_app(Settings(_env_file=None))
    workspace_client(app, database, signed=False)
    admin = http(app)
    sign_in(admin, "fixture-admin")
    account(admin, "analyst-a")
    alice = http(app)
    sign_in(alice, "analyst-a")
    path = GRAPHS + "/" + graph_id
    assert explorer(repository, alice).get(path).status_code == 404
    monkeypatch.setenv("SOC_SQLITE_PATH", str(database.path))
    argv = [
        "auth",
        "assign-legacy",
        "--username",
        "fixture-admin",
        "--legacy-owner",
        legacy,
        "--target",
        target,
        "--environment",
        env,
    ]
    monkeypatch.setattr(sys, "argv", argv)
    auth_cli()
    assert capsys.readouterr().out.splitlines() == ["Preview 1", graph_id]
    assert explorer(repository, admin).get(path).status_code == 404
    monkeypatch.setattr(sys, "argv", [*argv, "--apply"])
    auth_cli()
    assert capsys.readouterr().out.splitlines() == ["Assigned 1", graph_id]
    auth_cli()
    assert capsys.readouterr().out.splitlines() == ["Assigned 0"]
    assert explorer(repository, alice).get(path).status_code == 404
    assert explorer(repository, admin).get(path).json()["revision"] == 7
    with database.read_only() as db:
        assert db.execute("SELECT document FROM investigation_graph").fetchone() == (
            document,
        )
