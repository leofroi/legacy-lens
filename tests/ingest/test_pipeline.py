"""End-to-end ingestion into the test database, including incremental re-indexing."""

import shutil
from pathlib import Path

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from legacylens.db.models import CodeUnitRow, EdgeRow, Repository, SourceFile, WindowChunkRow
from legacylens.ingest.pipeline import ingest_repository

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


@pytest.fixture
def repo_dir(tmp_path: Path) -> Path:
    target = tmp_path / "shop"
    shutil.copytree(FIXTURES / "asp", target)
    (target / "logo.gif").write_bytes(b"GIF89a")
    return target


def unit_ids(session: Session) -> dict[tuple[str, str | None, int | None], int]:
    rows = session.execute(
        select(SourceFile.path, CodeUnitRow.name, CodeUnitRow.part, CodeUnitRow.id).join(
            CodeUnitRow.file
        )
    )
    return {(path, name, part): unit_id for path, name, part, unit_id in rows}


def test_first_ingest_stores_files_units_and_edges(db_session: Session, repo_dir: Path) -> None:
    report = ingest_repository(db_session, repo_dir)

    assert report.repo_name == "shop"
    assert report.files_parsed == 5
    assert report.files_unchanged == 0
    assert report.skipped == {".gif": 1}
    assert report.units_by_kind == {"file_summary": 5, "procedure": 9, "asp_block": 4}
    assert report.edges_by_type == {
        "includes": 2,
        "calls": 5,
        "reads_table": 2,
        "writes_table": 4,
    }
    assert report.unresolved_includes == [("admin/report.asp", 2, "../missing.asp")]
    assert report.windows_written == 5  # small files: one window each
    assert db_session.scalar(select(func.count()).select_from(SourceFile)) == 5
    assert db_session.scalar(select(func.count()).select_from(EdgeRow)) == 13


def test_stored_content_is_masked(db_session: Session, repo_dir: Path) -> None:
    report = ingest_repository(db_session, repo_dir)

    contents = db_session.scalars(select(CodeUnitRow.content)).all()
    assert report.masked_secrets == 1
    assert not any("Sup3rS3cret" in content for content in contents)


def test_unit_lines_point_to_the_original_file(db_session: Session, repo_dir: Path) -> None:
    ingest_repository(db_session, repo_dir)

    unit = db_session.scalars(select(CodeUnitRow).where(CodeUnitRow.name == "LoadCustomer")).one()
    lines = (repo_dir / "inc_db.asp").read_text("utf-8").split("\n")
    assert unit.content == "\n".join(lines[unit.start_line - 1 : unit.end_line])


def test_reingest_without_changes_keeps_unit_ids(db_session: Session, repo_dir: Path) -> None:
    ingest_repository(db_session, repo_dir)
    before = unit_ids(db_session)

    report = ingest_repository(db_session, repo_dir)

    assert report.files_parsed == 0
    assert report.files_unchanged == 5
    assert report.windows_written == 0
    assert unit_ids(db_session) == before
    assert db_session.scalar(select(func.count()).select_from(EdgeRow)) == 13


def test_changed_file_is_rewritten_and_edges_are_rebuilt(
    db_session: Session, repo_dir: Path
) -> None:
    ingest_repository(db_session, repo_dir)
    before = unit_ids(db_session)
    report_page = repo_dir / "admin" / "report.asp"
    report_page.write_text(
        report_page.read_text("utf-8").replace("Call SaveOrder(0)\n", ""), encoding="utf-8"
    )

    report = ingest_repository(db_session, repo_dir)

    after = unit_ids(db_session)
    assert report.files_parsed == 1
    assert report.files_unchanged == 4
    assert (
        after[("inc_db.asp", "LoadCustomer", None)] == before[("inc_db.asp", "LoadCustomer", None)]
    )
    assert (
        after[("admin/report.asp", "page_block_1", None)]
        != before[("admin/report.asp", "page_block_1", None)]
    )
    assert report.edges_by_type["calls"] == 4
    assert report.windows_written == 1


def test_windows_are_masked_and_point_to_the_original_lines(
    db_session: Session, repo_dir: Path
) -> None:
    ingest_repository(db_session, repo_dir, window_tokens=30, window_overlap_tokens=5)

    rows = db_session.execute(
        select(SourceFile.path, WindowChunkRow)
        .join(WindowChunkRow.file)
        .order_by(WindowChunkRow.id)
    ).all()
    assert len(rows) > 5  # the larger fixtures need several windows
    assert not any("Sup3rS3cret" in window.content for _, window in rows)
    for path, window in rows:
        lines = (repo_dir / path).read_text("utf-8").split("\n")
        expected = "\n".join(lines[window.start_line - 1 : window.end_line])
        assert window.content == expected or "***REDACTED***" in window.content


def test_deleted_file_is_removed(db_session: Session, repo_dir: Path) -> None:
    ingest_repository(db_session, repo_dir)
    (repo_dir / "util_b.asp").unlink()

    report = ingest_repository(db_session, repo_dir)

    paths = db_session.scalars(select(SourceFile.path)).all()
    assert report.files_removed == 1
    assert "util_b.asp" not in paths
    # FormatMoney is no longer ambiguous: one candidate, repo-wide confidence.
    confidences = db_session.scalars(
        select(EdgeRow.confidence).where(EdgeRow.edge_type == "calls")
    ).all()
    assert 0.6 in [round(c, 2) for c in confidences]


def test_repository_row_records_path_and_time(db_session: Session, repo_dir: Path) -> None:
    ingest_repository(db_session, repo_dir, name="custom")

    repo = db_session.scalars(select(Repository)).one()
    assert repo.name == "custom"
    assert repo.source_path == str(repo_dir.resolve())
    assert repo.indexed_at is not None
