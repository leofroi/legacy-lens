"""The golden dataset: hand-written questions and the code that answers them (DESIGN.md §8.1).

Relevant code is named by stable ids (`path#unit name`), not database ids, so the dataset
survives re-indexing. The ids are resolved to line ranges against the indexed repository.
"""

import difflib
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from legacylens.db.models import CodeUnitRow, Repository, SourceFile

Category = Literal["locate", "explain", "impact", "data"]
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
UnitId = Annotated[str, StringConstraints(pattern=r"^[^#]+#[^#]+$")]


class GoldenError(ValueError):
    """The dataset is malformed or does not match the indexed code. Lists every problem."""


class GoldenQuestion(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: Text
    repo: Text
    category: Category
    question: Text
    relevant: list[UnitId] = Field(min_length=1)
    """Every unit needed to answer, as `path#unit name`."""
    reference_answer: Text


@dataclass(frozen=True)
class Target:
    """A relevant unit and the lines it covers (all its parts, if it was split)."""

    unit_id: str
    path: str
    start_line: int
    end_line: int


def load_golden(path: Path) -> list[GoldenQuestion]:
    questions: list[GoldenQuestion] = []
    problems: list[str] = []
    seen: set[str] = set()
    for number, line in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), 1):
        if not line.strip():
            continue
        try:
            question = GoldenQuestion.model_validate_json(line)
        except ValidationError as exc:
            details = "; ".join(
                f"{'.'.join(map(str, e['loc'])) or 'json'}: {e['msg']}" for e in exc.errors()
            )
            problems.append(f"line {number}: {details}")
            continue
        if question.id in seen:
            problems.append(f"line {number}: duplicate id {question.id}")
        seen.add(question.id)
        questions.append(question)
    if not questions and not problems:
        problems.append(f"{path} has no questions")
    if problems:
        raise GoldenError("\n".join(problems))
    return questions


def resolve_targets(
    session: Session, questions: Sequence[GoldenQuestion]
) -> dict[str, list[Target]]:
    """Line ranges of the relevant units of each question, by question id."""
    units = {repo: _units(session, repo) for repo in {q.repo for q in questions}}
    targets: dict[str, list[Target]] = {}
    problems: list[str] = []
    for question in questions:
        known = units[question.repo]
        if not known:
            problems.append(f"{question.id}: repository {question.repo} is not indexed")
            continue
        targets[question.id] = []
        for unit_id in dict.fromkeys(question.relevant):
            if unit_id in known:
                targets[question.id].append(known[unit_id])
                continue
            close = difflib.get_close_matches(unit_id, known, n=1)
            hint = f" (did you mean {close[0]}?)" if close else ""
            problems.append(f"{question.id}: unknown unit {unit_id}{hint}")
    if problems:
        raise GoldenError("\n".join(problems))
    return targets


def find_units(session: Session, repo: str, text: str) -> list[Target]:
    """Units whose id contains `text` (case-insensitive), to look up ids while writing."""
    units = _units(session, repo).values()
    found = [unit for unit in units if text.lower() in unit.unit_id.lower()]
    return sorted(found, key=lambda unit: (unit.path, unit.start_line))


def _units(session: Session, repo: str) -> dict[str, Target]:
    rows = session.execute(
        select(
            SourceFile.path,
            CodeUnitRow.name,
            func.min(CodeUnitRow.start_line),
            func.max(CodeUnitRow.end_line),
        )
        .join(CodeUnitRow.file)
        .join(SourceFile.repository)
        .where(Repository.name == repo, CodeUnitRow.name.is_not(None))
        .group_by(SourceFile.path, CodeUnitRow.name)
    )
    return {f"{path}#{name}": Target(f"{path}#{name}", path, s, e) for path, name, s, e in rows}
