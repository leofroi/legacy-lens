"""GET /health: is the service up and is the database usable?"""

import logging
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Response, status
from pydantic import BaseModel
from sqlalchemy import Engine
from sqlalchemy.exc import SQLAlchemyError

from legacylens.db.session import get_engine, installed_extensions

logger = logging.getLogger(__name__)

router = APIRouter()


class HealthResponse(BaseModel):
    status: Literal["ok", "degraded", "unavailable"]
    database: Literal["ok", "error"]
    extensions: dict[str, bool]


@router.get("/health")
def health(response: Response, engine: Annotated[Engine, Depends(get_engine)]) -> HealthResponse:
    # Sync endpoint: FastAPI runs it in a threadpool, so the blocking DB call is fine.
    try:
        extensions = installed_extensions(engine)
    except SQLAlchemyError:
        logger.exception("Health check could not reach the database")
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        return HealthResponse(status="unavailable", database="error", extensions={})

    if not all(extensions.values()):
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        return HealthResponse(status="degraded", database="ok", extensions=extensions)

    return HealthResponse(status="ok", database="ok", extensions=extensions)
