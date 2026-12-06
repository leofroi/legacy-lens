"""Shared fixtures. DB tests run against the docker-compose test database."""

import os
from collections.abc import Iterator
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session

from legacylens.api.app import create_app
from legacylens.db.session import get_engine

ROOT = Path(__file__).resolve().parents[1]
TEST_DATABASE_URL = os.environ.get(
    "LEGACYLENS_TEST_DATABASE_URL",
    "postgresql+psycopg://legacylens:legacylens@localhost:5433/legacylens_test",
)


@pytest.fixture(scope="session")
def alembic_config() -> Config:
    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(ROOT / "migrations"))
    cfg.set_main_option("sqlalchemy.url", TEST_DATABASE_URL)
    return cfg


@pytest.fixture(scope="session")
def db_engine(alembic_config: Config) -> Iterator[Engine]:
    """Test database migrated to head once per test session."""
    command.upgrade(alembic_config, "head")
    engine = create_engine(TEST_DATABASE_URL, pool_pre_ping=True)
    yield engine
    engine.dispose()


@pytest.fixture
def client(db_engine: Engine) -> Iterator[TestClient]:
    app = create_app()
    app.dependency_overrides[get_engine] = lambda: db_engine
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def db_session(db_engine: Engine) -> Iterator[Session]:
    """A session whose work (commits included) is rolled back after the test."""
    with db_engine.connect() as connection:
        transaction = connection.begin()
        with Session(bind=connection, join_transaction_mode="create_savepoint") as session:
            yield session
        transaction.rollback()
