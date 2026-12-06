"""Vector search over code units (config B) or fixed-size windows (config A)."""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from sqlalchemy import select
from sqlalchemy.orm import Session

from legacylens.db.models import CodeUnitRow, SourceFile, WindowChunkRow

Strategy = Literal["units", "windows"]


class NoEmbeddingsError(LookupError):
    """The repository has nothing embedded for the requested strategy."""


@dataclass(frozen=True)
class Chunk:
    source: Literal["unit", "window"]
    id: int
    path: str
    start_line: int
    end_line: int
    kind: str
    name: str | None
    content: str
    score: float
    """Cosine similarity to the question (1 = same direction)."""

    @property
    def location(self) -> str:
        return f"{self.path}:{self.start_line}-{self.end_line}"


def vector_search(
    session: Session,
    repo_id: int,
    query_vector: Sequence[float],
    strategy: Strategy,
    k: int,
) -> list[Chunk]:
    if strategy == "units":
        return _search_units(session, repo_id, query_vector, k)
    return _search_windows(session, repo_id, query_vector, k)


def _search_units(
    session: Session, repo_id: int, query_vector: Sequence[float], k: int
) -> list[Chunk]:
    distance = CodeUnitRow.embedding.cosine_distance(query_vector).label("distance")
    rows = session.execute(
        select(CodeUnitRow, SourceFile.path, distance)
        .join(CodeUnitRow.file)
        .where(SourceFile.repo_id == repo_id, CodeUnitRow.embedding.is_not(None))
        .order_by(distance)
        .limit(k)
    ).all()
    if not rows and not _has_vectors(session, repo_id, CodeUnitRow):
        raise NoEmbeddingsError("no embedded code units")
    return [
        Chunk(
            source="unit",
            id=unit.id,
            path=path,
            start_line=unit.start_line,
            end_line=unit.end_line,
            kind=unit.kind,
            name=unit.name,
            content=unit.content,
            score=1.0 - dist,
        )
        for unit, path, dist in rows
    ]


def _search_windows(
    session: Session, repo_id: int, query_vector: Sequence[float], k: int
) -> list[Chunk]:
    distance = WindowChunkRow.embedding.cosine_distance(query_vector).label("distance")
    rows = session.execute(
        select(WindowChunkRow, SourceFile.path, distance)
        .join(WindowChunkRow.file)
        .where(SourceFile.repo_id == repo_id, WindowChunkRow.embedding.is_not(None))
        .order_by(distance)
        .limit(k)
    ).all()
    if not rows and not _has_vectors(session, repo_id, WindowChunkRow):
        raise NoEmbeddingsError("no embedded windows")
    return [
        Chunk(
            source="window",
            id=window.id,
            path=path,
            start_line=window.start_line,
            end_line=window.end_line,
            kind="window",
            name=None,
            content=window.content,
            score=1.0 - dist,
        )
        for window, path, dist in rows
    ]


def _has_vectors(
    session: Session, repo_id: int, model: type[CodeUnitRow] | type[WindowChunkRow]
) -> bool:
    found = session.scalar(
        select(model.id)
        .join(model.file)
        .where(SourceFile.repo_id == repo_id, model.embedding.is_not(None))
        .limit(1)
    )
    return found is not None
