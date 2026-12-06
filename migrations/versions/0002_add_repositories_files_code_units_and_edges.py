"""Add repositories, files, code units and edges.

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-06
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002"
down_revision: str | Sequence[str] | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "repositories",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("source_path", sa.Text(), nullable=False),
        sa.Column("indexed_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("name"),
    )
    op.create_table(
        "files",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("repo_id", sa.Integer(), nullable=False),
        sa.Column("path", sa.Text(), nullable=False),
        sa.Column("language", sa.String(length=32), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.ForeignKeyConstraint(["repo_id"], ["repositories.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("repo_id", "path"),
    )
    op.create_table(
        "code_units",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("file_id", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(length=32), nullable=False),
        sa.Column("name", sa.Text(), nullable=True),
        sa.Column("signature", sa.Text(), nullable=True),
        sa.Column("start_line", sa.Integer(), nullable=False),
        sa.Column("end_line", sa.Integer(), nullable=False),
        sa.Column("part", sa.Integer(), nullable=True),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.ForeignKeyConstraint(["file_id"], ["files.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_code_units_file_id", "code_units", ["file_id"], unique=False)
    op.create_table(
        "edges",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("src_unit", sa.Integer(), nullable=False),
        sa.Column("dst_unit", sa.Integer(), nullable=True),
        sa.Column("dst_table", sa.Text(), nullable=True),
        sa.Column("edge_type", sa.String(length=32), nullable=False),
        sa.Column("confidence", sa.Float(), server_default=sa.text("1.0"), nullable=False),
        sa.CheckConstraint(
            "(dst_unit IS NULL) <> (dst_table IS NULL)", name="edges_one_destination"
        ),
        sa.ForeignKeyConstraint(["dst_unit"], ["code_units.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["src_unit"], ["code_units.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_edges_dst_table", "edges", ["dst_table"], unique=False)
    op.create_index("ix_edges_dst_unit", "edges", ["dst_unit"], unique=False)
    op.create_index("ix_edges_src_unit", "edges", ["src_unit"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_edges_src_unit", table_name="edges")
    op.drop_index("ix_edges_dst_unit", table_name="edges")
    op.drop_index("ix_edges_dst_table", table_name="edges")
    op.drop_table("edges")
    op.drop_index("ix_code_units_file_id", table_name="code_units")
    op.drop_table("code_units")
    op.drop_table("files")
    op.drop_table("repositories")
