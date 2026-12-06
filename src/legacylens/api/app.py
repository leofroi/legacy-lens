"""FastAPI application factory. Run locally with: uv run uvicorn legacylens.api.app:app --reload"""

from fastapi import FastAPI

from legacylens.api import ask, health


def create_app() -> FastAPI:
    app = FastAPI(title="LegacyLens", version="0.1.0")
    app.include_router(health.router)
    app.include_router(ask.router)
    return app


app = create_app()
