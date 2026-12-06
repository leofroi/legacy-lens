"""ORM models for the stage 1 schema (DESIGN.md §5). Later stages add columns by migration."""

from datetime import datetime
from decimal import Decimal
from typing import Any

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from legacylens.config import EMBEDDING_DIMENSIONS
from legacylens.db.base import Base


def _hnsw_index(name: str) -> Index:
    """Approximate nearest-neighbour index for cosine distance (`<=>`)."""
    return Index(
        name,
        "embedding",
        postgresql_using="hnsw",
        postgresql_ops={"embedding": "vector_cosine_ops"},
    )


class Repository(Base):
    __tablename__ = "repositories"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(Text, unique=True)
    source_path: Mapped[str] = mapped_column(Text)
    indexed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    files: Mapped[list[SourceFile]] = relationship(
        back_populates="repository", cascade="all, delete-orphan", passive_deletes=True
    )


class SourceFile(Base):
    __tablename__ = "files"
    __table_args__ = (UniqueConstraint("repo_id", "path"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    repo_id: Mapped[int] = mapped_column(ForeignKey("repositories.id", ondelete="CASCADE"))
    path: Mapped[str] = mapped_column(Text)
    language: Mapped[str] = mapped_column(String(32))
    content_hash: Mapped[str] = mapped_column(String(64))
    """SHA-256 of the raw file bytes: unchanged files are not parsed again."""

    repository: Mapped[Repository] = relationship(back_populates="files")
    units: Mapped[list[CodeUnitRow]] = relationship(
        back_populates="file", cascade="all, delete-orphan", passive_deletes=True
    )
    windows: Mapped[list[WindowChunkRow]] = relationship(
        back_populates="file", cascade="all, delete-orphan", passive_deletes=True
    )


class CodeUnitRow(Base):
    __tablename__ = "code_units"
    __table_args__ = (
        Index("ix_code_units_file_id", "file_id"),
        _hnsw_index("ix_code_units_embedding"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    file_id: Mapped[int] = mapped_column(ForeignKey("files.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(String(32))
    name: Mapped[str | None] = mapped_column(Text)
    signature: Mapped[str | None] = mapped_column(Text)
    start_line: Mapped[int] = mapped_column(Integer)
    end_line: Mapped[int] = mapped_column(Integer)
    part: Mapped[int | None] = mapped_column(Integer)
    content: Mapped[str] = mapped_column(Text)
    """Already masked (DESIGN.md §4.4)."""
    content_hash: Mapped[str] = mapped_column(String(64))
    """SHA-256 of the masked content: unchanged units keep their row (and embedding)."""
    embedding: Mapped[list[float] | None] = mapped_column(Vector(EMBEDDING_DIMENSIONS))

    file: Mapped[SourceFile] = relationship(back_populates="units")


class EdgeRow(Base):
    __tablename__ = "edges"
    __table_args__ = (
        CheckConstraint("(dst_unit IS NULL) <> (dst_table IS NULL)", name="edges_one_destination"),
        Index("ix_edges_src_unit", "src_unit"),
        Index("ix_edges_dst_unit", "dst_unit"),
        Index("ix_edges_dst_table", "dst_table"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    src_unit: Mapped[int] = mapped_column(ForeignKey("code_units.id", ondelete="CASCADE"))
    dst_unit: Mapped[int | None] = mapped_column(ForeignKey("code_units.id", ondelete="CASCADE"))
    dst_table: Mapped[str | None] = mapped_column(Text)
    edge_type: Mapped[str] = mapped_column(String(32))
    confidence: Mapped[float] = mapped_column(Float, default=1.0, server_default=text("1.0"))


class WindowChunkRow(Base):
    """Fixed-size line windows over a whole file: the chunking of evaluation config A."""

    __tablename__ = "window_chunks"
    __table_args__ = (
        Index("ix_window_chunks_file_id", "file_id"),
        _hnsw_index("ix_window_chunks_embedding"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    file_id: Mapped[int] = mapped_column(ForeignKey("files.id", ondelete="CASCADE"))
    start_line: Mapped[int] = mapped_column(Integer)
    end_line: Mapped[int] = mapped_column(Integer)
    content: Mapped[str] = mapped_column(Text)
    """Already masked, like code_units.content."""
    content_hash: Mapped[str] = mapped_column(String(64))
    embedding: Mapped[list[float] | None] = mapped_column(Vector(EMBEDDING_DIMENSIONS))

    file: Mapped[SourceFile] = relationship(back_populates="windows")


class EmbeddingCacheRow(Base):
    """Vectors by (model, SHA-256 of the exact embedded text). Survives re-indexing, so text
    that was already embedded is never paid for twice."""

    __tablename__ = "embedding_cache"

    model: Mapped[str] = mapped_column(Text, primary_key=True)
    text_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    embedding: Mapped[list[float]] = mapped_column(Vector(EMBEDDING_DIMENSIONS))


class QueryLog(Base):
    """One row per question: what was retrieved, the answer, timings, tokens and cost."""

    __tablename__ = "query_logs"

    id: Mapped[int] = mapped_column(primary_key=True)
    question: Mapped[str] = mapped_column(Text)
    config: Mapped[dict[str, Any]] = mapped_column(JSONB)
    retrieved: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    answer: Mapped[str | None] = mapped_column(Text)
    timings_ms: Mapped[dict[str, float]] = mapped_column(JSONB)
    tokens_in: Mapped[int] = mapped_column(Integer)
    tokens_out: Mapped[int] = mapped_column(Integer)
    cost_usd: Mapped[Decimal] = mapped_column(Numeric(10, 6))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
