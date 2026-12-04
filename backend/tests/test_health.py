import asyncio
import socket
from pathlib import Path

import httpx

from soc_graphrag.core.config import PROJECT_ROOT, Settings
from soc_graphrag.main import create_app


async def read_health(settings: Settings) -> tuple[httpx.Response, httpx.Response]:
    app = create_app(settings)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            return await client.get("/api/v1/health/live"), await client.get("/api/v1/health/ready")


def test_readiness_reports_real_neo4j_connection_failure(tmp_path: Path) -> None:
    with socket.socket() as reserved_port:
        reserved_port.bind(("127.0.0.1", 0))
        port = reserved_port.getsockname()[1]
        settings = Settings(
            _env_file=None,
            data_dir=tmp_path,
            sqlite_path="test.sqlite3",
            neo4j_uri=f"bolt://127.0.0.1:{port}",
            neo4j_password="test-unused-password",
        )
        live, ready = asyncio.run(read_health(settings))
    assert live.status_code == 200
    assert live.json() == {"status": "alive"}
    assert ready.status_code == 503
    assert ready.json() == {
        "status": "not_ready",
        "dependencies": {"sqlite": "available", "neo4j": "unavailable"},
    }


def test_liveness_survives_an_unusable_sqlite_path(tmp_path: Path) -> None:
    file_instead_of_directory = tmp_path / "file"
    file_instead_of_directory.touch()
    settings = Settings(
        _env_file=None,
        data_dir=file_instead_of_directory,
        sqlite_path="metadata/test.sqlite3",
        neo4j_password="",
    )
    live, ready = asyncio.run(read_health(settings))
    assert live.status_code == 200
    assert ready.status_code == 503
    assert ready.json() == {
        "status": "not_ready",
        "dependencies": {"sqlite": "unavailable", "neo4j": "unavailable"},
    }


def test_relative_sqlite_paths_resolve_from_checkout(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    settings = Settings(_env_file=None, data_dir="data", sqlite_path="metadata/test.sqlite3")
    assert settings.sqlite_database == PROJECT_ROOT / "data" / "metadata" / "test.sqlite3"
