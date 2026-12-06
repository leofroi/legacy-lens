"""ORM models for the stage 1 schema (DESIGN.md §5). Later stages add columns by migration."""

from datetime import datetime

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from legacylens.db.base import Base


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


class CodeUnitRow(Base):
    __tablename__ = "code_units"
    __table_args__ = (Index("ix_code_units_file_id", "file_id"),)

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
    """SHA-256 of the masked content: the embedding cache key from stage 2 on."""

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
