"""Citations found in an answer, each one checked by code (DESIGN.md §7).

The check says whether the model was given the lines it cites, not whether those lines
support the claim: that is the judge's job.
"""

import re
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Literal, Protocol

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from legacylens.db.models import SourceFile, WindowChunkRow
from legacylens.parsing.files import SUPPORTED_EXTENSIONS
from legacylens.parsing.models import UnitKind

CitationStatus = Literal["verified", "not_in_context", "invalid"]
CitedBy = Literal["path", "fragment_number"]

_BRACKETS = re.compile(r"\[([^\[\]\n]+)\]")
_CITATION = re.compile(
    r"(?P<path>.+?)"
    r"(?::(?P<start>\d+)(?:\s*[-–]\s*(?P<end>\d+))?)?"
    r"(?:\s+\([^()]*\))?"  # the "(procedure SaveOrder)" label of a fragment header
)
_LINES = re.compile(r"(?P<start>\d+)(?:\s*[-–]\s*(?P<end>\d+))?")
_INDEXING = re.compile(r"[\w)]")
"""A bracket right after one of these is code (`rs[0]`), not a fragment number."""


class Fragment(Protocol):
    """What the check needs to know about a fragment sent to the model."""

    @property
    def path(self) -> str: ...
    @property
    def start_line(self) -> int: ...
    @property
    def end_line(self) -> int: ...
    @property
    def kind(self) -> str: ...


@dataclass(frozen=True)
class Citation:
    cited_path: str
    """The path, or the fragment number, as the model wrote it."""
    path: str | None
    """The indexed path it refers to; None if there is none, or more than one."""
    start_line: int | None
    end_line: int | None
    """Both None when the citation names a file without lines, or a fragment that was not
    sent. A fragment number without lines takes those of the fragment."""
    status: CitationStatus
    """verified: every cited line was sent to the model (without lines: some fragment of the
    file was). not_in_context: it exists in the index, but was not sent. invalid: the path is
    unknown or ambiguous, the lines do not exist, or no fragment has that number."""
    normalized: bool
    """True if `cited_path` was shortened or written differently and matched one file."""
    cited_by: CitedBy
    """path: the requested format, `[a.asp:1-5]`. fragment_number: `[1]`, the position of the
    fragment in the prompt."""


@dataclass(frozen=True)
class _Reference:
    text: str
    start: int | None
    end: int | None
    cited_by: CitedBy


def verify_citations(
    answer: str, chunks: Sequence[Fragment], last_lines: Mapping[str, int]
) -> list[Citation]:
    """Check each distinct citation in `answer` against the fragments sent to the model
    (`chunks`, in prompt order) and the indexed files (`last_lines`: path -> last line)."""
    citations = []
    for ref in dict.fromkeys(_extract(answer, len(chunks))):
        start, end = ref.start, ref.end
        if ref.cited_by == "path":
            path = _resolve(ref.text, last_lines)
        else:
            fragment = _fragment(ref.text, chunks)
            path = fragment.path if fragment else None
            if fragment and start is None:
                start, end = fragment.start_line, fragment.end_line
        citations.append(
            Citation(
                cited_path=ref.text,
                path=path,
                start_line=start,
                end_line=end,
                status=_status(path, start, end, chunks, last_lines),
                normalized=ref.cited_by == "path" and path is not None and path != ref.text,
                cited_by=ref.cited_by,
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


def _extract(answer: str, sent: int) -> Iterator[_Reference]:
    """Find `[a.asp:1-5]`, `[a.asp]`, `[a.asp:1-5, 9; b.asp:2]`, and the fragment numbers
    `[1]`, `[1, 3]`, `[2-5]` and `[1:10-20]` (fragment 1, lines 10-20)."""
    for brackets in _BRACKETS.finditer(answer):
        is_code = _INDEXING.match(answer[brackets.start() - 1 : brackets.start()]) is not None
        cited: tuple[str, CitedBy] | None = None  # what a number after a comma belongs to
        for item in re.split(r"[,;]", brackets.group(1)):
            item = item.strip().strip("`")
            lines = _LINES.fullmatch(item)
            if lines:
                if cited is not None:
                    yield _with_lines(*cited, lines)
                elif not is_code:
                    yield from _fragment_numbers(item, lines, sent)
                continue
            match = _CITATION.fullmatch(item)
            if match is None:
                continue
            candidate = match.group("path")
            if match.group("start"):
                cited = (candidate, "fragment_number" if candidate.isdecimal() else "path")
                yield _with_lines(*cited, match)
            elif PurePosixPath(candidate).suffix.lower() in SUPPORTED_EXTENSIONS:
                cited = (candidate, "path")
                yield _Reference(candidate, None, None, "path")


def _with_lines(text: str, cited_by: CitedBy, match: re.Match[str]) -> _Reference:
    return _Reference(text, *_range(match), cited_by)


def _range(match: re.Match[str]) -> tuple[int, int]:
    start = int(match.group("start"))
    return start, int(match.group("end") or start)


def _fragment_numbers(item: str, match: re.Match[str], sent: int) -> Iterator[_Reference]:
    """One reference per fragment that exists, and a single one for the rest of the range, so
    that `[1-9999]` does not become thousands of invalid citations."""
    start, end = _range(match)
    for number in range(max(start, 1), min(end, sent) + 1):
        yield _Reference(str(number), None, None, "fragment_number")
    if not 1 <= start <= end <= sent:
        yield _Reference(item, None, None, "fragment_number")


def _fragment(text: str, chunks: Sequence[Fragment]) -> Fragment | None:
    """The n-th fragment of the prompt, counting from 1 as its headers do."""
    number = int(text) if text.isdecimal() else 0
    return chunks[number - 1] if 1 <= number <= len(chunks) else None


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
    chunks: Sequence[Fragment],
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
