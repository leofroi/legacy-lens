from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine

from legacylens.api.app import create_app
from legacylens.db.session import get_engine


def test_health_ok_when_database_is_migrated(client: TestClient) -> None:
    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "database": "ok",
        "extensions": {"vector": True, "pg_trgm": True},
    }


def test_health_degraded_when_extensions_are_missing(
    client: TestClient, alembic_config: Config
) -> None:
    command.downgrade(alembic_config, "base")
    try:
        response = client.get("/health")
    finally:
        command.upgrade(alembic_config, "head")

    assert response.status_code == 503
    body = response.json()
    assert body["status"] == "degraded"
    assert body["database"] == "ok"
    assert body["extensions"] == {"vector": False, "pg_trgm": False}


def test_health_unavailable_when_database_is_unreachable() -> None:
    # Port 1 on localhost: nothing listens there, so the connection is refused fast.
    unreachable = create_engine(
        "postgresql+psycopg://nobody:nothing@127.0.0.1:1/none",
        connect_args={"connect_timeout": 2},
    )
    app = create_app()
    app.dependency_overrides[get_engine] = lambda: unreachable

    with TestClient(app) as client:
        response = client.get("/health")

    assert response.status_code == 503
    assert response.json() == {"status": "unavailable", "database": "error", "extensions": {}}
