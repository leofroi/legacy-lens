"""Parser output types (plain dataclasses: no database or I/O here)."""

from dataclasses import dataclass, field
from enum import StrEnum

from legacylens.parsing.vbscript import ProcedureSpan


class Language(StrEnum):
    VBSCRIPT_ASP = "vbscript_asp"
    VB6 = "vb6"


class UnitKind(StrEnum):
    PROCEDURE = "procedure"
    ASP_BLOCK = "asp_block"
    FILE_SUMMARY = "file_summary"
    FORM_EVENT = "form_event"


class EdgeType(StrEnum):
    CALLS = "calls"
    INCLUDES = "includes"
    READS_TABLE = "reads_table"
    WRITES_TABLE = "writes_table"


@dataclass(frozen=True)
class UnitRef:
    path: str
    index: int
    """Position in ParsedFile.units."""


@dataclass(frozen=True)
class Edge:
    src: UnitRef
    edge_type: EdgeType
    dst: UnitRef | None = None
    dst_table: str | None = None
    confidence: float = 1.0


@dataclass(frozen=True)
class CodeUnit:
    kind: UnitKind
    name: str
    start_line: int
    end_line: int
    content: str
    """Raw source lines start..end (file_summary: generated text describing the file)."""
    signature: str | None = None
    part: int | None = None
    """1..n when a large unit was split; every part keeps the unit's name and signature."""


@dataclass(frozen=True)
class ParsedFile:
    path: str
    """Path relative to the repository root, with forward slashes."""
    language: Language
    lines: list[str]
    """Original source lines (newline-normalized); line N is lines[N - 1]."""
    code_lines: list[str]
    """Code view: same lines, with everything that is not code blanked."""
    procedures: list[ProcedureSpan]
    units: list[CodeUnit] = field(default_factory=list)
    module_name: str | None = None
    project_members: tuple[str, ...] = ()
    """For .vbp files: member file paths relative to the project file."""
