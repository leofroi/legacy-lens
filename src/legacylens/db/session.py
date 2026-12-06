"""Engine creation and database checks."""

from functools import lru_cache

from sqlalchemy import Engine, create_engine, text

from legacylens.config import get_settings

REQUIRED_EXTENSIONS: tuple[str, ...] = ("vector", "pg_trgm")


@lru_cache
def get_engine() -> Engine:
    """Process-wide engine (it owns the connection pool). Also used as a FastAPI dependency."""
    return create_engine(get_settings().database_url, pool_pre_ping=True)


def installed_extensions(engine: Engine) -> dict[str, bool]:
    """Report which required extensions are installed. Raises if the database is unreachable."""
    with engine.connect() as conn:
        rows = conn.execute(
            text("SELECT extname FROM pg_extension WHERE extname = ANY(:names)"),
            {"names": list(REQUIRED_EXTENSIONS)},
        )
        found = set(rows.scalars())
    return {name: name in found for name in REQUIRED_EXTENSIONS}
