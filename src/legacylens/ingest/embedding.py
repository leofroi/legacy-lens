"""Embed code units and fixed-size windows that do not have a vector yet.

Vectors are cached by (model, SHA-256 of the exact embedded text): when a file is rewritten
and its units get new ids, unchanged text is served from the cache instead of the API.
"""

import hashlib
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from legacylens.config import EMBEDDING_DIMENSIONS
from legacylens.db.models import (
    CodeUnitRow,
    EmbeddingCacheRow,
    Repository,
    SourceFile,
    WindowChunkRow,
)
from legacylens.providers.base import Embedder, ProviderError

DEFAULT_BATCH_SIZE = 64
_LOOKUP_CHUNK = 1000


@dataclass
class EmbedReport:
    units: int = 0
    windows: int = 0
    cache_hits: int = 0
    """Rows filled from the cache, without calling the provider."""
    texts_sent: int = 0
    tokens: int = 0
    """Tokens billed by the provider in this run."""
    seconds: float = 0.0


def unit_text(path: str, unit: CodeUnitRow) -> str:
    """What gets embedded for a unit: where it lives, what it is, and its code. Later parts of
    a split unit repeat the signature so they still say which procedure they belong to."""
    part = f" (part {unit.part})" if unit.part else ""
    header = f"File: {path}\n{unit.kind} {unit.name or ''}{part}".rstrip()
    signature = f"\n{unit.signature}" if unit.part and unit.part > 1 and unit.signature else ""
    return f"{header}{signature}\n{unit.content}"


def window_text(path: str, window: WindowChunkRow) -> str:
    return f"File: {path} (lines {window.start_line}-{window.end_line})\n{window.content}"


def embed_repository(
    session: Session,
    repo_name: str,
    embedder: Embedder,
    batch_size: int = DEFAULT_BATCH_SIZE,
    checkpoint: Callable[[], None] | None = None,
) -> EmbedReport:
    """Fill missing embeddings for one repository. `checkpoint` runs after each batch (the CLI
    commits there, so an interrupted run keeps what it already paid for)."""
    started = time.perf_counter()
    report = EmbedReport()
    repo_filter = SourceFile.repo_id == (
        select(Repository.id).where(Repository.name == repo_name).scalar_subquery()
    )
    units = session.execute(
        select(CodeUnitRow, SourceFile.path)
        .join(CodeUnitRow.file)
        .where(repo_filter, CodeUnitRow.embedding.is_(None))
        .order_by(CodeUnitRow.id)
    ).all()
    windows = session.execute(
        select(WindowChunkRow, SourceFile.path)
        .join(WindowChunkRow.file)
        .where(repo_filter, WindowChunkRow.embedding.is_(None))
        .order_by(WindowChunkRow.id)
    ).all()

    pending: list[tuple[CodeUnitRow | WindowChunkRow, str, str]] = []
    for unit, path in units:
        pending.append((unit, *_with_hash(unit_text(path, unit))))
    for window, path in windows:
        pending.append((window, *_with_hash(window_text(path, window))))
    report.units, report.windows = len(units), len(windows)

    cached = _cached_vectors(session, embedder.model, [h for _, _, h in pending])
    missing: dict[str, str] = {}
    for row, text, text_hash in pending:
        if text_hash in cached:
            row.embedding = cached[text_hash]
            report.cache_hits += 1
        else:
            missing.setdefault(text_hash, text)
    session.flush()

    by_hash: dict[str, list[CodeUnitRow | WindowChunkRow]] = {}
    for row, _, text_hash in pending:
        if text_hash not in cached:
            by_hash.setdefault(text_hash, []).append(row)

    items = list(missing.items())
    for start in range(0, len(items), batch_size):
        batch = items[start : start + batch_size]
        result = embedder.embed([text for _, text in batch], "document")
        _check_vectors(result.vectors, len(batch))
        report.texts_sent += len(batch)
        report.tokens += result.tokens
        for (text_hash, _), vector in zip(batch, result.vectors, strict=True):
            session.add(
                EmbeddingCacheRow(model=embedder.model, text_hash=text_hash, embedding=vector)
            )
            for row in by_hash[text_hash]:
                row.embedding = vector
        session.flush()
        if checkpoint is not None:
            checkpoint()

    report.seconds = time.perf_counter() - started
    return report


def embed_queries(
    session: Session, embedder: Embedder, questions: Sequence[str]
) -> list[list[float]]:
    """Question vectors, in order, cached so repeating an evaluation costs no API calls.

    Providers embed the same text differently as a query and as a document, so questions get
    their own cache key."""
    hashes = [_with_hash(f"query\n{question}")[1] for question in questions]
    vectors = _cached_vectors(session, embedder.model, hashes)
    missing = {h: q for h, q in zip(hashes, questions, strict=True) if h not in vectors}
    if missing:
        result = embedder.embed(list(missing.values()), "query")
        _check_vectors(result.vectors, len(missing))
        for text_hash, vector in zip(missing, result.vectors, strict=True):
            session.add(
                EmbeddingCacheRow(model=embedder.model, text_hash=text_hash, embedding=vector)
            )
            vectors[text_hash] = vector
        session.flush()
    return [vectors[text_hash] for text_hash in hashes]


def _with_hash(text: str) -> tuple[str, str]:
    return text, hashlib.sha256(text.encode("utf-8")).hexdigest()


def _cached_vectors(session: Session, model: str, hashes: Sequence[str]) -> dict[str, list[float]]:
    found: dict[str, list[float]] = {}
    unique = sorted(set(hashes))
    for start in range(0, len(unique), _LOOKUP_CHUNK):
        rows = session.execute(
            select(EmbeddingCacheRow.text_hash, EmbeddingCacheRow.embedding).where(
                EmbeddingCacheRow.model == model,
                EmbeddingCacheRow.text_hash.in_(unique[start : start + _LOOKUP_CHUNK]),
            )
        )
        found.update({text_hash: list(vector) for text_hash, vector in rows})
    return found


def _check_vectors(vectors: list[list[float]], expected: int) -> None:
    if len(vectors) != expected:
        raise ProviderError(f"embedder returned {len(vectors)} vectors for {expected} texts")
    if any(len(v) != EMBEDDING_DIMENSIONS for v in vectors):
        raise ProviderError(f"embedder returned vectors that are not {EMBEDDING_DIMENSIONS}-d")
