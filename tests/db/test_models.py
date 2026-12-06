"""Schema behaviour that the ingestion relies on: cascades and the edge destination check."""

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from legacylens.db.models import CodeUnitRow, EdgeRow, Repository, SourceFile, WindowChunkRow


def make_unit(name: str, line: int = 1) -> CodeUnitRow:
    return CodeUnitRow(
        kind="procedure",
        name=name,
        start_line=line,
        end_line=line + 2,
        content=f"Sub {name}()\nEnd Sub",
        content_hash=name,
    )


def test_deleting_a_file_cascades_to_units_and_their_edges(db_session: Session) -> None:
    caller, callee = make_unit("Caller"), make_unit("Callee", 5)
    repo = Repository(
        name="demo",
        source_path="/tmp/demo",
        files=[
            SourceFile(path="a.asp", language="vbscript_asp", content_hash="h1", units=[caller]),
            SourceFile(path="b.asp", language="vbscript_asp", content_hash="h2", units=[callee]),
        ],
    )
    db_session.add(repo)
    db_session.flush()
    db_session.add(EdgeRow(src_unit=caller.id, dst_unit=callee.id, edge_type="calls"))
    db_session.add(EdgeRow(src_unit=caller.id, dst_table="ORDERS", edge_type="reads_table"))
    db_session.flush()

    db_session.delete(repo.files[1])
    db_session.flush()

    remaining = db_session.scalars(select(EdgeRow.edge_type)).all()
    assert remaining == ["reads_table"]
    assert db_session.scalar(select(func.count()).select_from(CodeUnitRow)) == 1


def test_edge_default_confidence_is_one(db_session: Session) -> None:
    unit = make_unit("A")
    db_session.add(
        Repository(
            name="demo",
            source_path="/tmp/demo",
            files=[
                SourceFile(path="a.asp", language="vbscript_asp", content_hash="h", units=[unit])
            ],
        )
    )
    db_session.flush()
    db_session.add(EdgeRow(src_unit=unit.id, dst_table="T", edge_type="reads_table"))
    db_session.flush()

    assert db_session.scalar(select(EdgeRow.confidence)) == 1.0


@pytest.mark.parametrize(("dst_unit", "dst_table"), [(None, None), ("self", "T")])
def test_edge_needs_exactly_one_destination(
    db_session: Session, dst_unit: str | None, dst_table: str | None
) -> None:
    unit = make_unit("A")
    db_session.add(
        Repository(
            name="demo",
            source_path="/tmp/demo",
            files=[
                SourceFile(path="a.asp", language="vbscript_asp", content_hash="h", units=[unit])
            ],
        )
    )
    db_session.flush()

    db_session.add(
        EdgeRow(
            src_unit=unit.id,
            dst_unit=unit.id if dst_unit else None,
            dst_table=dst_table,
            edge_type="calls",
        )
    )
    with pytest.raises(IntegrityError):
        db_session.flush()


def test_vectors_round_trip_and_order_by_cosine_distance(db_session: Session) -> None:
    near, far = make_unit("Near"), make_unit("Far", 5)
    near.embedding = [1.0, 0.0] + [0.0] * 1022
    far.embedding = [0.0, 1.0] + [0.0] * 1022
    repo = Repository(
        name="vectors",
        source_path="/tmp/vectors",
        files=[
            SourceFile(path="a.asp", language="vbscript_asp", content_hash="h", units=[near, far])
        ],
    )
    db_session.add(repo)
    db_session.flush()

    query = [0.9, 0.1] + [0.0] * 1022
    names = db_session.scalars(
        select(CodeUnitRow.name).order_by(CodeUnitRow.embedding.cosine_distance(query))
    ).all()

    assert names == ["Near", "Far"]
    db_session.expire(near)
    assert near.embedding is not None
    assert len(near.embedding) == 1024


def test_deleting_a_file_cascades_to_its_windows(db_session: Session) -> None:
    window = WindowChunkRow(start_line=1, end_line=40, content="x", content_hash="h")
    repo = Repository(
        name="windows",
        source_path="/tmp/windows",
        files=[
            SourceFile(path="a.asp", language="vbscript_asp", content_hash="h", windows=[window])
        ],
    )
    db_session.add(repo)
    db_session.flush()

    db_session.delete(repo.files[0])
    db_session.flush()

    assert db_session.scalar(select(func.count()).select_from(WindowChunkRow)) == 0
