"""Schema behaviour that the ingestion relies on: cascades and the edge destination check."""

from collections.abc import Iterator

import pytest
from sqlalchemy import Engine, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from legacylens.db.models import CodeUnitRow, EdgeRow, Repository, SourceFile


@pytest.fixture
def session(db_engine: Engine) -> Iterator[Session]:
    """A session whose work is rolled back after the test."""
    with db_engine.connect() as connection:
        transaction = connection.begin()
        with Session(bind=connection, join_transaction_mode="create_savepoint") as session:
            yield session
        transaction.rollback()


def make_unit(name: str, line: int = 1) -> CodeUnitRow:
    return CodeUnitRow(
        kind="procedure",
        name=name,
        start_line=line,
        end_line=line + 2,
        content=f"Sub {name}()\nEnd Sub",
        content_hash=name,
    )


def test_deleting_a_file_cascades_to_units_and_their_edges(session: Session) -> None:
    caller, callee = make_unit("Caller"), make_unit("Callee", 5)
    repo = Repository(
        name="demo",
        source_path="/tmp/demo",
        files=[
            SourceFile(path="a.asp", language="vbscript_asp", content_hash="h1", units=[caller]),
            SourceFile(path="b.asp", language="vbscript_asp", content_hash="h2", units=[callee]),
        ],
    )
    session.add(repo)
    session.flush()
    session.add(EdgeRow(src_unit=caller.id, dst_unit=callee.id, edge_type="calls"))
    session.add(EdgeRow(src_unit=caller.id, dst_table="ORDERS", edge_type="reads_table"))
    session.flush()

    session.delete(repo.files[1])
    session.flush()

    remaining = session.scalars(select(EdgeRow.edge_type)).all()
    assert remaining == ["reads_table"]
    assert session.scalar(select(func.count()).select_from(CodeUnitRow)) == 1


def test_edge_default_confidence_is_one(session: Session) -> None:
    unit = make_unit("A")
    session.add(
        Repository(
            name="demo",
            source_path="/tmp/demo",
            files=[
                SourceFile(path="a.asp", language="vbscript_asp", content_hash="h", units=[unit])
            ],
        )
    )
    session.flush()
    session.add(EdgeRow(src_unit=unit.id, dst_table="T", edge_type="reads_table"))
    session.flush()

    assert session.scalar(select(EdgeRow.confidence)) == 1.0


@pytest.mark.parametrize(("dst_unit", "dst_table"), [(None, None), ("self", "T")])
def test_edge_needs_exactly_one_destination(
    session: Session, dst_unit: str | None, dst_table: str | None
) -> None:
    unit = make_unit("A")
    session.add(
        Repository(
            name="demo",
            source_path="/tmp/demo",
            files=[
                SourceFile(path="a.asp", language="vbscript_asp", content_hash="h", units=[unit])
            ],
        )
    )
    session.flush()

    session.add(
        EdgeRow(
            src_unit=unit.id,
            dst_unit=unit.id if dst_unit else None,
            dst_table=dst_table,
            edge_type="calls",
        )
    )
    with pytest.raises(IntegrityError):
        session.flush()
