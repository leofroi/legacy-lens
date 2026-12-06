"""Check indexed units against the files on disk and print a random sample to review by eye.

    uv run python scripts/check_units.py snitz-forums [-n 5] [--seed 1]

Every stored unit (except file summaries) must equal its line range in the original file,
after masking. Exits with status 1 if any unit does not.
"""

import argparse
import random
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from legacylens.db.models import CodeUnitRow, Repository, SourceFile
from legacylens.db.session import get_engine
from legacylens.ingest.masking import mask_secrets
from legacylens.parsing.text import normalize_newlines

ENCODINGS = ("utf-8", "cp1252", "latin-1")


def read_lines(path: Path) -> list[str]:
    data = path.read_bytes()
    for encoding in ENCODINGS:
        try:
            return normalize_newlines(data.decode(encoding)).split("\n")
        except UnicodeDecodeError:
            continue
    raise AssertionError("unreachable")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("repo", help="repository name, as stored by the ingestion")
    parser.add_argument("-n", type=int, default=5, help="units to print")
    parser.add_argument("--seed", type=int, default=1)
    args = parser.parse_args()

    with Session(get_engine()) as session:
        repo = session.scalars(select(Repository).where(Repository.name == args.repo)).one()
        rows = session.execute(
            select(SourceFile.path, CodeUnitRow)
            .join(CodeUnitRow.file)
            .where(SourceFile.repo_id == repo.id, CodeUnitRow.kind != "file_summary")
        ).all()

        root = Path(repo.source_path)
        cache: dict[str, list[str]] = {}
        mismatches = 0
        for path, unit in rows:
            lines = cache.setdefault(path, read_lines(root / path))
            expected = mask_secrets("\n".join(lines[unit.start_line - 1 : unit.end_line])).text
            if unit.content != expected:
                mismatches += 1
                print(f"MISMATCH {path}:{unit.start_line}-{unit.end_line} {unit.name}")

        print(f"{len(rows)} units checked against the source files, {mismatches} mismatches\n")
        for path, unit in random.Random(args.seed).sample(rows, min(args.n, len(rows))):
            part = f" (part {unit.part})" if unit.part else ""
            print(f"--- {path}:{unit.start_line}-{unit.end_line}  {unit.kind} {unit.name}{part}")
            content = unit.content.split("\n")
            print("\n".join(content[:6]))
            if len(content) > 8:
                print(f"    ... {len(content) - 8} more lines ...")
                print("\n".join(content[-2:]))
            print()
    return 1 if mismatches else 0


if __name__ == "__main__":
    raise SystemExit(main())
