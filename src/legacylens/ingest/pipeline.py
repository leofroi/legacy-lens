"""Ingest a local repository: parse, mask, store units and rebuild the dependency graph.

Incremental re-indexing (DESIGN.md §4.6): every file is parsed on each run (it is cheap and
the graph needs all of them), but the database rows of a file are only rewritten when its
units changed. Unchanged units keep their ids, so later stages can cache embeddings per unit.
"""

import hashlib
import time
from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import delete, insert, select
from sqlalchemy.orm import Session

from legacylens.db.models import CodeUnitRow, EdgeRow, Repository, SourceFile, WindowChunkRow
from legacylens.ingest.masking import mask_secrets
from legacylens.parsing.files import SUPPORTED_EXTENSIONS, parse_file
from legacylens.parsing.graph import build_graph
from legacylens.parsing.models import CodeUnit, Edge, ParsedFile, UnitRef
from legacylens.parsing.units import DEFAULT_MAX_TOKENS, line_windows

DEFAULT_WINDOW_TOKENS = 800
DEFAULT_WINDOW_OVERLAP_TOKENS = 100

_ENCODINGS = ("utf-8", "cp1252", "latin-1")
"""Legacy code is often Windows-1252; latin-1 never fails, so it is the last resort."""

UnitKey = tuple[str, str, int, int, int | None]


@dataclass
class IngestReport:
    repo_name: str
    files_parsed: int = 0
    """Files whose units were (re)written."""
    files_unchanged: int = 0
    files_removed: int = 0
    windows_written: int = 0
    """Fixed-size windows (evaluation config A) rebuilt in this run."""
    skipped: Counter[str] = field(default_factory=Counter)
    """Unsupported files by extension."""
    units_by_kind: Counter[str] = field(default_factory=Counter)
    edges_by_type: Counter[str] = field(default_factory=Counter)
    unresolved_includes: list[tuple[str, int, str]] = field(default_factory=list)
    masked_secrets: int = 0
    seconds: float = 0.0


@dataclass(frozen=True)
class _PreparedUnit:
    unit: CodeUnit
    content: str
    signature: str | None
    content_hash: str

    @property
    def key(self) -> UnitKey:
        u = self.unit
        return (u.kind.value, u.name, u.start_line, u.end_line, u.part)


def ingest_repository(
    session: Session,
    root: Path,
    name: str | None = None,
    max_tokens: int = DEFAULT_MAX_TOKENS,
    window_tokens: int = DEFAULT_WINDOW_TOKENS,
    window_overlap_tokens: int = DEFAULT_WINDOW_OVERLAP_TOKENS,
) -> IngestReport:
    """Index `root` into the database. The caller owns the transaction (commit/rollback)."""
    started = time.perf_counter()
    root = root.resolve()
    report = IngestReport(repo_name=name or root.name)

    sources, file_hashes = _read_sources(root, report)
    parsed = [
        result
        for path, text in sources.items()
        if (result := parse_file(path, text, max_tokens)) is not None
    ]
    graph = build_graph(parsed)
    report.unresolved_includes = graph.unresolved_includes

    repo = _get_or_create_repository(session, report.repo_name, root)
    stored = {
        f.path: f for f in session.scalars(select(SourceFile).where(SourceFile.repo_id == repo.id))
    }

    with_windows = set(
        session.scalars(
            select(WindowChunkRow.file_id)
            .join(WindowChunkRow.file)
            .where(SourceFile.repo_id == repo.id)
            .distinct()
        )
    )

    unit_ids: dict[UnitRef, int] = {}
    for parsed_file in graph.files:
        previous = stored.get(parsed_file.path)
        file_changed = previous is None or previous.content_hash != file_hashes[parsed_file.path]
        prepared = [_prepare(unit, report) for unit in parsed_file.units]
        for unit in parsed_file.units:
            report.units_by_kind[unit.kind.value] += 1
        row, ids = _store_file(session, repo, previous, parsed_file, file_hashes, prepared, report)
        unit_ids.update({UnitRef(parsed_file.path, i): unit_id for i, unit_id in enumerate(ids)})
        if file_changed or row.id not in with_windows:
            report.windows_written += _store_windows(
                session, row, parsed_file, window_tokens, window_overlap_tokens
            )

    for path, row in stored.items():
        if path not in sources:
            session.delete(row)
            report.files_removed += 1
    session.flush()

    _store_edges(session, repo, graph.edges, unit_ids, report)
    repo.indexed_at = datetime.now(UTC)
    session.flush()
    report.seconds = time.perf_counter() - started
    return report


def _read_sources(root: Path, report: IngestReport) -> tuple[dict[str, str], dict[str, str]]:
    sources: dict[str, str] = {}
    hashes: dict[str, str] = {}
    for path in sorted(root.rglob("*")):
        relative = path.relative_to(root)
        if not path.is_file() or any(part.startswith(".") for part in relative.parts):
            continue
        extension = path.suffix.lower()
        if extension not in SUPPORTED_EXTENSIONS:
            report.skipped[extension or "(none)"] += 1
            continue
        data = path.read_bytes()
        key = relative.as_posix()
        hashes[key] = hashlib.sha256(data).hexdigest()
        sources[key] = _decode(data)
    return sources, hashes


def _decode(data: bytes) -> str:
    for encoding in _ENCODINGS:
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise AssertionError("latin-1 decodes any byte sequence")


def _prepare(unit: CodeUnit, report: IngestReport) -> _PreparedUnit:
    content = mask_secrets(unit.content)
    signature = mask_secrets(unit.signature).text if unit.signature else None
    report.masked_secrets += content.count
    digest = hashlib.sha256(content.text.encode("utf-8")).hexdigest()
    return _PreparedUnit(unit, content.text, signature, digest)


def _get_or_create_repository(session: Session, name: str, root: Path) -> Repository:
    repo = session.scalars(select(Repository).where(Repository.name == name)).one_or_none()
    if repo is None:
        repo = Repository(name=name, source_path=str(root))
        session.add(repo)
        session.flush()
    repo.source_path = str(root)
    return repo


def _store_file(
    session: Session,
    repo: Repository,
    row: SourceFile | None,
    parsed: ParsedFile,
    file_hashes: dict[str, str],
    prepared: list[_PreparedUnit],
    report: IngestReport,
) -> tuple[SourceFile, list[int]]:
    """Write one file's units if they changed; return the file row and the unit ids in
    ParsedFile.units order."""
    file_hash = file_hashes[parsed.path]
    if row is None:
        row = SourceFile(
            repo_id=repo.id,
            path=parsed.path,
            language=parsed.language.value,
            content_hash=file_hash,
        )
        session.add(row)
        session.flush()
        existing: list[CodeUnitRow] = []
    else:
        existing = list(
            session.scalars(
                select(CodeUnitRow).where(CodeUnitRow.file_id == row.id).order_by(CodeUnitRow.id)
            )
        )

    same_units = row.content_hash == file_hash and [_row_key(u) for u in existing] == [
        p.key for p in prepared
    ]
    if same_units:
        # Same file and same units. A summary can still change (e.g. a table prefix defined
        # in another file changed), so contents are refreshed in place, keeping the ids.
        for unit_row, unit in zip(existing, prepared, strict=True):
            if unit_row.content_hash != unit.content_hash:
                unit_row.content = unit.content
                unit_row.content_hash = unit.content_hash
                unit_row.embedding = None  # stale: re-embedded (or served from the cache)
        report.files_unchanged += 1
        return row, [u.id for u in existing]

    session.execute(delete(CodeUnitRow).where(CodeUnitRow.file_id == row.id))
    row.content_hash = file_hash
    row.language = parsed.language.value
    new_rows = [
        CodeUnitRow(
            file_id=row.id,
            kind=p.unit.kind.value,
            name=p.unit.name,
            signature=p.signature,
            start_line=p.unit.start_line,
            end_line=p.unit.end_line,
            part=p.unit.part,
            content=p.content,
            content_hash=p.content_hash,
        )
        for p in prepared
    ]
    session.add_all(new_rows)
    session.flush()
    report.files_parsed += 1
    return row, [u.id for u in new_rows]


def _store_windows(
    session: Session,
    row: SourceFile,
    parsed: ParsedFile,
    window_tokens: int,
    overlap_tokens: int,
) -> int:
    """Replace the file's fixed-size windows and return how many were written. Masking keeps
    line numbers, so the whole file is masked once and then cut by lines."""
    session.execute(delete(WindowChunkRow).where(WindowChunkRow.file_id == row.id))
    lines = mask_secrets("\n".join(parsed.lines)).text.split("\n")
    windows = []
    for first, last in line_windows(lines, window_tokens, overlap_tokens):
        content = "\n".join(lines[first : last + 1])
        if not content.strip():
            continue
        windows.append(
            WindowChunkRow(
                file_id=row.id,
                start_line=first + 1,
                end_line=last + 1,
                content=content,
                content_hash=hashlib.sha256(content.encode("utf-8")).hexdigest(),
            )
        )
    session.add_all(windows)
    return len(windows)


def _row_key(row: CodeUnitRow) -> UnitKey:
    return (row.kind, row.name or "", row.start_line, row.end_line, row.part)


def _store_edges(
    session: Session,
    repo: Repository,
    edges: list[Edge],
    unit_ids: dict[UnitRef, int],
    report: IngestReport,
) -> None:
    """Edges are cheap to compute, so they are always rebuilt from scratch."""
    repo_units = select(CodeUnitRow.id).join(CodeUnitRow.file).where(SourceFile.repo_id == repo.id)
    session.execute(delete(EdgeRow).where(EdgeRow.src_unit.in_(repo_units)))
    rows = [
        {
            "src_unit": unit_ids[edge.src],
            "dst_unit": unit_ids[edge.dst] if edge.dst is not None else None,
            "dst_table": edge.dst_table,
            "edge_type": edge.edge_type.value,
            "confidence": edge.confidence,
        }
        for edge in edges
    ]
    if rows:
        session.execute(insert(EdgeRow), rows)
    report.edges_by_type.update(row["edge_type"] for row in rows)
