"""Invariants over the real sample repositories (skipped when sample-repos/ is missing).

Run scripts/fetch_sample_repos.py first. These tests do not use the database.
"""

from pathlib import Path

import pytest

from legacylens.ingest.pipeline import _decode
from legacylens.parsing.files import SUPPORTED_EXTENSIONS, parse_file
from legacylens.parsing.graph import build_graph
from legacylens.parsing.models import UnitKind

SAMPLES = Path(__file__).resolve().parents[1] / "sample-repos"
REPOS = ["snitz-forums", "vb6-inventory-parfum"]

pytestmark = pytest.mark.samples


@pytest.fixture(scope="module", params=REPOS)
def parsed_repo(request: pytest.FixtureRequest):
    root = SAMPLES / request.param
    if not root.is_dir():
        pytest.skip("sample repos not fetched (run scripts/fetch_sample_repos.py)")
    files = []
    for path in sorted(root.rglob("*")):
        relative = path.relative_to(root)
        supported = path.suffix.lower() in SUPPORTED_EXTENSIONS
        if path.is_file() and ".git" not in relative.parts and supported:
            files.append(parse_file(relative.as_posix(), _decode(path.read_bytes())))
    return build_graph(files)


def test_units_match_their_source_lines(parsed_repo) -> None:
    for parsed in parsed_repo.files:
        for unit in parsed.units:
            if unit.kind is UnitKind.FILE_SUMMARY:
                continue
            assert 1 <= unit.start_line <= unit.end_line <= len(parsed.lines)
            assert unit.content == "\n".join(parsed.lines[unit.start_line - 1 : unit.end_line])


def test_every_procedure_ends_at_its_end_statement(parsed_repo) -> None:
    for parsed in parsed_repo.files:
        for procedure in parsed.procedures:
            last = parsed.code_lines[procedure.end_line - 1].strip().lower()
            assert last.startswith("end ") or ":" in last, (parsed.path, procedure.name)


def test_edges_point_to_existing_units(parsed_repo) -> None:
    units = {f.path: f.units for f in parsed_repo.files}
    for edge in parsed_repo.edges:
        assert edge.src.index < len(units[edge.src.path])
        if edge.dst is not None:
            assert edge.dst.index < len(units[edge.dst.path])
        assert 0 < edge.confidence <= 1
