"""POST /ask: question in, answer with citations, fragments, timings, tokens and cost out."""

import logging
from collections.abc import Iterator
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from legacylens.config import get_settings
from legacylens.db.session import get_engine
from legacylens.generation.ask import RepositoryNotFoundError, ask
from legacylens.generation.citations import CitationStatus, CitedBy
from legacylens.providers.base import Embedder, LLMClient, ProviderError
from legacylens.providers.factory import embedding_pricing, get_embedder, get_llm, llm_pricing
from legacylens.retrieval.vector import NoEmbeddingsError

logger = logging.getLogger(__name__)

router = APIRouter()


def get_session(engine: Annotated[Engine, Depends(get_engine)]) -> Iterator[Session]:
    """One transaction per request: committed if the endpoint succeeds."""
    with Session(engine) as session, session.begin():
        yield session


def _embedder() -> Embedder:
    try:
        return get_embedder()
    except ProviderError as exc:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(exc)) from exc


class AskRequest(BaseModel):
    question: str = Field(min_length=3, max_length=2000)
    repo: str
    strategy: Literal["units", "windows"] = "units"
    """units = one chunk per code unit (config B); windows = fixed-size windows (config A)."""
    k: int = Field(default_factory=lambda: get_settings().retrieval_k, ge=1, le=30)


class CitationOut(BaseModel):
    cited_path: str
    path: str | None
    start_line: int | None
    end_line: int | None
    status: CitationStatus
    normalized: bool
    cited_by: CitedBy


class ChunkOut(BaseModel):
    source: Literal["unit", "window"]
    id: int
    path: str
    start_line: int
    end_line: int
    kind: str
    name: str | None
    score: float
    content: str


class TokensOut(BaseModel):
    embedding: int
    input: int
    output: int


class AskResponse(BaseModel):
    answer: str
    citations: list[CitationOut]
    """Every citation in the answer, checked by code. The answer itself is never changed."""
    no_citations: bool
    """True if the answer cites nothing."""
    chunks: list[ChunkOut]
    """Fragments sent to the model, in rank order."""
    chunks_dropped: int
    """Retrieved fragments left out because they did not fit the model's context budget."""
    timings_ms: dict[str, float]
    tokens: TokensOut
    cost_usd: float
    model: str
    query_log_id: int


@router.post("/ask")
def ask_question(
    request: AskRequest,
    session: Annotated[Session, Depends(get_session)],
    embedder: Annotated[Embedder, Depends(_embedder)],
    llm: Annotated[LLMClient, Depends(get_llm)],
) -> AskResponse:
    try:
        result = ask(
            session,
            request.repo,
            request.question,
            request.strategy,
            request.k,
            embedder,
            llm,
            embedding_pricing(),
            llm_pricing(),
        )
    except RepositoryNotFoundError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"unknown repository: {exc}") from exc
    except NoEmbeddingsError as exc:
        detail = f"{exc}: run the ingestion with embeddings for this repository"
        raise HTTPException(status.HTTP_409_CONFLICT, detail) from exc
    except ProviderError as exc:
        logger.warning("Provider failed while answering: %s", exc)
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(exc)) from exc

    return AskResponse(
        answer=result.answer,
        citations=[CitationOut(**vars(c)) for c in result.citations],
        no_citations=not result.citations,
        chunks=[
            ChunkOut(
                source=c.source,
                id=c.id,
                path=c.path,
                start_line=c.start_line,
                end_line=c.end_line,
                kind=c.kind,
                name=c.name,
                score=round(c.score, 4),
                content=c.content,
            )
            for c in result.chunks
        ],
        chunks_dropped=result.chunks_dropped,
        timings_ms=result.timings_ms,
        tokens=TokensOut(
            embedding=result.embedding_tokens,
            input=result.input_tokens,
            output=result.output_tokens,
        ),
        cost_usd=round(result.cost_usd, 6),
        model=llm.model,
        query_log_id=result.log_id,
    )
