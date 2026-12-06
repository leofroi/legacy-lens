"""Entry point: parse one source file into a ParsedFile with its code units."""

from pathlib import PurePosixPath

from legacylens.parsing.asp import server_code_view
from legacylens.parsing.models import CodeUnit, Language, ParsedFile, UnitKind
from legacylens.parsing.text import normalize_newlines
from legacylens.parsing.units import (
    DEFAULT_MAX_TOKENS,
    declaration_lines,
    raw_unit,
    split_large_unit,
    top_level_regions,
)
from legacylens.parsing.vb6 import is_event_handler, parse_vbp, vb6_code_view
from legacylens.parsing.vbscript import find_procedures

ASP_EXTENSIONS = frozenset({".asp", ".inc", ".asa"})
VB6_EXTENSIONS = frozenset({".frm", ".ctl", ".cls", ".bas"})
PROJECT_EXTENSIONS = frozenset({".vbp"})
SUPPORTED_EXTENSIONS = ASP_EXTENSIONS | VB6_EXTENSIONS | PROJECT_EXTENSIONS

_DESCRIPTIONS = {
    ".asp": "Classic ASP",
    ".inc": "Classic ASP include",
    ".asa": "Classic ASP application file",
    ".frm": "VB6 form",
    ".ctl": "VB6 user control",
    ".cls": "VB6 class",
    ".bas": "VB6 module",
    ".vbp": "VB6 project",
}
_EVENT_EXTENSIONS = frozenset({".frm", ".ctl"})


def parse_file(path: str, source: str, max_tokens: int = DEFAULT_MAX_TOKENS) -> ParsedFile | None:
    """Parse `source` (the file at repo-relative `path`). Returns None if unsupported."""
    path = path.replace("\\", "/")
    extension = PurePosixPath(path).suffix.lower()
    if extension in ASP_EXTENSIONS:
        parsed = _parse_asp(path, source)
    elif extension in VB6_EXTENSIONS:
        parsed = _parse_vb6(path, source, extension)
    elif extension in PROJECT_EXTENSIONS:
        parsed = _parse_vbp(path, source)
    else:
        return None

    parsed.units[:] = [part for unit in parsed.units for part in split_large_unit(unit, max_tokens)]
    return parsed


def _parse_asp(path: str, source: str) -> ParsedFile:
    lines = normalize_newlines(source).split("\n")
    code_lines = server_code_view(source).split("\n")
    procedures = find_procedures(code_lines)

    units = [
        raw_unit(UnitKind.PROCEDURE, p.qualified_name, lines, p.start_line, p.end_line, p.signature)
        for p in procedures
    ]
    for index, (start, end) in enumerate(top_level_regions(code_lines, procedures), start=1):
        units.append(raw_unit(UnitKind.ASP_BLOCK, f"page_block_{index}", lines, start, end))

    parsed = ParsedFile(path, Language.VBSCRIPT_ASP, lines, code_lines, procedures)
    summary = _summary_header(parsed) + [_names_line("Procedures", procedures)]
    parsed.units.extend(_ordered(_summary_unit(parsed, summary), units))
    return parsed


def _parse_vb6(path: str, source: str, extension: str) -> ParsedFile:
    lines = normalize_newlines(source).split("\n")
    view = vb6_code_view(source)
    procedures = find_procedures(view.lines)

    units: list[CodeUnit] = []
    events, others = [], []
    for p in procedures:
        is_event = extension in _EVENT_EXTENSIONS and is_event_handler(p.name, view.controls)
        kind = UnitKind.FORM_EVENT if is_event else UnitKind.PROCEDURE
        (events if is_event else others).append(p)
        units.append(raw_unit(kind, p.qualified_name, lines, p.start_line, p.end_line, p.signature))

    parsed = ParsedFile(
        path, Language.VB6, lines, view.lines, procedures, module_name=view.module_name
    )
    summary = _summary_header(parsed)
    if view.module_name:
        summary.append(f"Module: {view.module_name}")
    summary.append(_names_line("Procedures", others))
    if events:
        summary.append(_names_line("Event handlers", events))
    declarations = declaration_lines(view.lines, procedures)
    if declarations:
        summary.append("Declarations:")
        summary.extend(f"  {line}" for line in declarations)
    parsed.units.extend(_ordered(_summary_unit(parsed, summary), units))
    return parsed


def _parse_vbp(path: str, source: str) -> ParsedFile:
    lines = normalize_newlines(source).split("\n")
    project = parse_vbp(source)
    parsed = ParsedFile(
        path,
        Language.VB6,
        lines,
        [""] * len(lines),
        [],
        module_name=project.name,
        project_members=project.members,
    )
    summary = _summary_header(parsed)
    if project.name:
        summary.append(f"Project: {project.name}")
    if project.startup:
        summary.append(f"Startup: {project.startup}")
    summary.append("Members: " + ", ".join(project.members))
    parsed.units.append(_summary_unit(parsed, summary))
    return parsed


def _summary_header(parsed: ParsedFile) -> list[str]:
    extension = PurePosixPath(parsed.path).suffix.lower()
    return [f"File: {parsed.path} ({_DESCRIPTIONS[extension]})"]


def _names_line(label: str, procedures: list) -> str:  # type: ignore[type-arg]
    return f"{label}: " + (", ".join(p.qualified_name for p in procedures) or "(none)")


def _summary_unit(parsed: ParsedFile, summary_lines: list[str]) -> CodeUnit:
    return CodeUnit(
        kind=UnitKind.FILE_SUMMARY,
        name=PurePosixPath(parsed.path).name,
        start_line=1,
        end_line=_line_count(parsed.lines),
        content="\n".join(summary_lines),
    )


def _line_count(lines: list[str]) -> int:
    """Number of lines, not counting the empty string after a trailing newline."""
    return max(1, len(lines) - 1 if lines and lines[-1] == "" else len(lines))


def _ordered(summary: CodeUnit, units: list[CodeUnit]) -> list[CodeUnit]:
    return [summary, *sorted(units, key=lambda u: u.start_line)]
