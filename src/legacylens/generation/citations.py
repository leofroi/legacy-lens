"""Citations found in an answer, each one checked by code (DESIGN.md §7).

The check says whether the model was given the lines it cites, not whether those lines
support the claim: that is the judge's job.
"""

import re
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Literal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from legacylens.db.models import SourceFile, WindowChunkRow
from legacylens.parsing.files import SUPPORTED_EXTENSIONS
from legacylens.parsing.models import UnitKind
from legacylens.retrieval.vector import Chunk

CitationStatus = Literal["verified", "not_in_context", "invalid"]

_BRACKETS = re.compile(r"\[([^\[\]\n]+)\]")
_CITATION = re.compile(
    r"(?P<path>.+?)"
    r"(?::(?P<start>\d+)(?:\s*[-–]\s*(?P<end>\d+))?)?"
    r"(?:\s+\([^()]*\))?"  # the "(procedure SaveOrder)" label of a fragment header
)
_LINES = re.compile(r"(?P<start>\d+)(?:\s*[-–]\s*(?P<end>\d+))?")


@dataclass(frozen=True)
class Citation:
    cited_path: str
    """The path exactly as the model wrote it."""
    path: str | None
    """The indexed path it refers to; None if there is none, or more than one."""
    start_line: int | None
    end_line: int | None
    """Both None when the citation names a file without lines."""
    status: CitationStatus
    """verified: every cited line was sent to the model (without lines: some fragment of the
    file was). not_in_context: it exists in the index, but was not sent. invalid: the path is
    unknown or ambiguous, or the lines do not exist."""
    normalized: bool
    """True if `cited_path` was shortened or written differently and matched one file."""


def verify_citations(
    answer: str, chunks: Sequence[Chunk], last_lines: Mapping[str, int]
) -> list[Citation]:
    """Check each distinct citation in `answer` against the fragments sent to the model
    (`chunks`) and the indexed files (`last_lines`: path -> last line)."""
    citations = []
    for cited_path, start, end in dict.fromkeys(_extract(answer)):
        path = _resolve(cited_path, last_lines)
        citations.append(
            Citation(
                cited_path=cited_path,
                path=path,
                start_line=start,
                end_line=end,
                status=_status(path, start, end, chunks, last_lines),
                normalized=path is not None and path != cited_path,
            )
        )
    return citations


def indexed_last_lines(session: Session, repo_id: int) -> dict[str, int]:
    """Path -> last line of every indexed file. The fixed windows cover whole files."""
    rows = session.execute(
        select(SourceFile.path, func.coalesce(func.max(WindowChunkRow.end_line), 0))
        .outerjoin(SourceFile.windows)
        .where(SourceFile.repo_id == repo_id)
        .group_by(SourceFile.path)
    )
    return {path: last_line for path, last_line in rows}


def _extract(answer: str) -> Iterator[tuple[str, int | None, int | None]]:
    """Yield (path, start, end) for `[a.asp:1-5]`, `[a.asp]` and `[a.asp:1-5, 9; b.asp:2]`."""
    for brackets in _BRACKETS.finditer(answer):
        path: str | None = None
        for item in re.split(r"[,;]", brackets.group(1)):
            item = item.strip().strip("`")
            lines = _LINES.fullmatch(item)
            if lines:
                # More lines of the previous path; on its own, `[1]` is a fragment number.
                if path is not None:
                    yield path, *_line_range(lines)
                continue
            match = _CITATION.fullmatch(item)
            if match is None:
                continue
            candidate = match.group("path")
            if match.group("start"):
                path = candidate
                yield path, *_line_range(match)
            elif PurePosixPath(candidate).suffix.lower() in SUPPORTED_EXTENSIONS:
                path = candidate
                yield path, None, None


def _line_range(match: re.Match[str]) -> tuple[int, int]:
    start = int(match.group("start"))
    return start, int(match.group("end") or start)


def _resolve(cited_path: str, paths: Mapping[str, int]) -> str | None:
    """The indexed path that `cited_path` names: the same one, or the only one that ends with
    it, comparing whole segments and ignoring case (as Windows, where this code runs, does)."""
    if cited_path in paths:
        return cited_path
    wanted = cited_path.replace("\\", "/").removeprefix("./").lstrip("/").lower()
    same = [path for path in paths if path.lower() == wanted]
    matches = same or [path for path in paths if path.lower().endswith(f"/{wanted}")]
    return matches[0] if len(matches) == 1 else None


def _status(
    path: str | None,
    start: int | None,
    end: int | None,
    chunks: Sequence[Chunk],
    last_lines: Mapping[str, int],
) -> CitationStatus:
    if path is None:
        return "invalid"
    sent = [c for c in chunks if c.path == path]
    if start is None or end is None:
        return "verified" if sent else "not_in_context"
    if not 1 <= start <= end <= last_lines[path]:
        return "invalid"
    if any((c.start_line, c.end_line) == (start, end) for c in sent):
        return "verified"
    # A file_summary spans the whole file but only holds a description of it, so it does not
    # count as having sent those lines.
    code = [c for c in sent if c.kind != UnitKind.FILE_SUMMARY]
    seen = all(
        any(c.start_line <= line <= c.end_line for c in code) for line in range(start, end + 1)
    )
    return "verified" if seen else "not_in_context"
