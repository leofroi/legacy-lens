"""Golden dataset: file format, and unit ids checked against the indexed repository."""

import json
import shutil
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from legacylens.db.models import CodeUnitRow, SourceFile
from legacylens.eval.golden import (
    GoldenError,
    GoldenQuestion,
    find_units,
    load_golden,
    resolve_targets,
)
from legacylens.ingest.pipeline import ingest_repository

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


def entry(**changes: object) -> dict[str, object]:
    return {
        "id": "locate-01",
        "repo": "shop",
        "category": "locate",
        "question": "Where are orders saved?",
        "relevant": ["inc_db.asp#SaveOrder"],
        "reference_answer": "In SaveOrder.",
    } | changes


def write(path: Path, *entries: dict[str, object]) -> Path:
    path.write_text("\n".join(json.dumps(e) for e in entries), encoding="utf-8")
    return path


def test_loads_questions_and_skips_blank_lines(tmp_path: Path) -> None:
    path = tmp_path / "golden.jsonl"
    # utf-8-sig: some Windows editors add a byte order mark.
    path.write_text(json.dumps(entry()) + "\n\n", encoding="utf-8-sig")

    questions = load_golden(path)

    assert [q.id for q in questions] == ["locate-01"]
    assert questions[0].relevant == ["inc_db.asp#SaveOrder"]


def test_reports_every_invalid_line_with_its_number(tmp_path: Path) -> None:
    path = write(
        tmp_path / "golden.jsonl",
        entry(),
        entry(id="locate-02", category="other"),
        entry(id="locate-03", relevant=[]),
        entry(id="locate-04", relevant=["SaveOrder"]),
        entry(id="locate-05", typo=1),
        entry(),
    )

    with pytest.raises(GoldenError) as error:
        load_golden(path)

    message = str(error.value)
    for line in (2, 3, 4, 5, 6):
        assert f"line {line}:" in message
    assert "line 1:" not in message
    assert "duplicate id locate-01" in message


def test_an_empty_dataset_is_an_error(tmp_path: Path) -> None:
    with pytest.raises(GoldenError, match="no questions"):
        load_golden(write(tmp_path / "golden.jsonl"))


@pytest.fixture
def shop(db_session: Session, tmp_path: Path) -> Session:
    shutil.copytree(FIXTURES / "asp", tmp_path / "shop")
    # A small limit splits units, so targets made of several parts are covered too.
    ingest_repository(db_session, tmp_path / "shop", max_tokens=60)
    return db_session


def test_a_split_unit_resolves_to_its_full_line_range(shop: Session) -> None:
    rows = shop.execute(
        select(SourceFile.path, CodeUnitRow.name, CodeUnitRow.start_line, CodeUnitRow.end_line)
        .join(CodeUnitRow.file)
        .where(CodeUnitRow.part.is_not(None))
    ).all()
    assert rows, "the fixture should have a split unit with this limit"
    path, name = rows[0].path, rows[0].name
    parts = [r for r in rows if (r.path, r.name) == (path, name)]
    assert len(parts) > 1
    question = GoldenQuestion.model_validate(entry(relevant=[f"{path}#{name}"]))

    [target] = resolve_targets(shop, [question])["locate-01"]

    assert (target.path, target.unit_id) == (path, f"{path}#{name}")
    assert target.start_line == min(r.start_line for r in parts)
    assert target.end_line == max(r.end_line for r in parts)


def test_unknown_units_and_repositories_are_reported_together(shop: Session) -> None:
    questions = [
        GoldenQuestion.model_validate(entry(relevant=["inc_db.asp#SaveOrdr"])),
        GoldenQuestion.model_validate(entry(id="x", repo="nope")),
    ]

    with pytest.raises(GoldenError) as error:
        resolve_targets(shop, questions)

    message = str(error.value)
    assert "locate-01: unknown unit inc_db.asp#SaveOrdr" in message
    assert "did you mean inc_db.asp#SaveOrder?" in message
    assert "x: repository nope is not indexed" in message


def test_find_units_matches_path_or_name_ignoring_case(shop: Session) -> None:
    found = find_units(shop, "shop", "saveorder")

    assert "inc_db.asp#SaveOrder" in [t.unit_id for t in found]
    assert all("saveorder" in t.unit_id.lower() for t in found)
