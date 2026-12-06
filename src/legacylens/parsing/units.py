"""Build code units (procedures, events, page blocks, file summaries) from parsed lines."""

import re
from collections.abc import Iterable

from legacylens.parsing.models import CodeUnit, UnitKind
from legacylens.parsing.vbscript import LogicalLine, ProcedureSpan, logical_lines

DEFAULT_MAX_TOKENS = 1500
DEFAULT_OVERLAP_TOKENS = 150
CHARS_PER_TOKEN = 4
"""Rough estimate used to size chunks. Billed token counts come from the providers."""

MAX_GAP_LINES = 10
"""Top-level code separated by more non-code lines than this starts a new asp_block."""

MAX_DECLARATION_LINES = 40

_CONTROL_FLOW = re.compile(
    r"^(if\b.*\bthen|else|elseif\b.*|end\s+(if|select|with)|for\b.*|next\b.*|do\b.*"
    r"|loop\b.*|while\b.*|wend|select\s+case\b.*|case\b.*|with\b.*)$",
    re.IGNORECASE,
)


def estimate_tokens(text: str) -> int:
    return -(-len(text) // CHARS_PER_TOKEN)


def raw_unit(
    kind: UnitKind,
    name: str,
    lines: list[str],
    start_line: int,
    end_line: int,
    signature: str | None = None,
) -> CodeUnit:
    content = "\n".join(lines[start_line - 1 : end_line])
    return CodeUnit(kind, name, start_line, end_line, content, signature)


def top_level_regions(
    code_lines: list[str], procedures: list[ProcedureSpan]
) -> list[tuple[int, int]]:
    """Line ranges of code outside procedures, grouped as described in DESIGN.md §4.2."""
    statements = [
        line
        for line in logical_lines(code_lines)
        if line.statements() and not _inside_procedure(line.start, procedures)
    ]
    regions: list[list[LogicalLine]] = []
    for line in statements:
        if regions and _joinable(regions[-1][-1].end, line.start, procedures, MAX_GAP_LINES):
            regions[-1].append(line)
        else:
            regions.append([line])

    merged = _merge_control_flow_fragments(regions, procedures)
    return [(region[0].start, region[-1].end) for region in merged]


def _inside_procedure(line: int, procedures: Iterable[ProcedureSpan]) -> bool:
    return any(p.start_line <= line <= p.end_line for p in procedures)


def _joinable(
    previous_end: int, next_start: int, procedures: list[ProcedureSpan], max_gap: int | None
) -> bool:
    if max_gap is not None and next_start - previous_end - 1 > max_gap:
        return False
    return not any(previous_end < p.start_line and p.end_line < next_start for p in procedures)


def _is_control_flow_only(region: list[LogicalLine]) -> bool:
    return all(
        _CONTROL_FLOW.match(" ".join(code.split()))
        for line in region
        for code, _ in line.statements()
    )


def _merge_control_flow_fragments(
    regions: list[list[LogicalLine]], procedures: list[ProcedureSpan]
) -> list[list[LogicalLine]]:
    """Fold regions that only hold `End If` / `Next` / ... into a neighbour without a
    procedure in between (previous first). If there is none, keep them as they are."""
    result: list[list[LogicalLine]] = []
    pending: list[LogicalLine] = []
    for region in regions:
        if pending and _joinable(pending[-1].end, region[0].start, procedures, None):
            region = pending + region
            pending = []
        elif pending:
            result.append(pending)
            pending = []

        if not _is_control_flow_only(region):
            result.append(region)
        elif result and _joinable(result[-1][-1].end, region[0].start, procedures, None):
            result[-1] = result[-1] + region
        else:
            pending = region
    if pending:
        result.append(pending)
    return result


def declaration_lines(code_lines: list[str], procedures: list[ProcedureSpan]) -> list[str]:
    """Module-level statements of a VB6 file (Dim/Const/Declare...), comments removed."""
    found = [
        " ".join(line.without_comment.split())
        for line in logical_lines(code_lines)
        if line.statements() and not _inside_procedure(line.start, procedures)
    ]
    return found[:MAX_DECLARATION_LINES]


def split_large_unit(
    unit: CodeUnit,
    max_tokens: int = DEFAULT_MAX_TOKENS,
    overlap_tokens: int = DEFAULT_OVERLAP_TOKENS,
) -> list[CodeUnit]:
    """Split by whole lines into overlapping parts. Each part keeps the name and signature
    (the signature is prepended when the part is embedded, so `content` stays citable)."""
    if estimate_tokens(unit.content) <= max_tokens:
        return [unit]

    lines = unit.content.split("\n")
    return [
        CodeUnit(
            kind=unit.kind,
            name=unit.name,
            start_line=unit.start_line + first,
            end_line=unit.start_line + last,
            content="\n".join(lines[first : last + 1]),
            signature=unit.signature,
            part=number,
        )
        for number, (first, last) in enumerate(line_windows(lines, max_tokens, overlap_tokens), 1)
    ]


def line_windows(lines: list[str], max_tokens: int, overlap_tokens: int) -> list[tuple[int, int]]:
    """Cover `lines` with windows of whole lines (0-based, inclusive) of at most `max_tokens`
    estimated tokens, overlapping by about `overlap_tokens`. A single longer line is a window
    of its own. Also used for the fixed-window chunking of evaluation config A."""
    max_chars = max_tokens * CHARS_PER_TOKEN
    overlap_chars = overlap_tokens * CHARS_PER_TOKEN
    windows: list[tuple[int, int]] = []
    first = 0
    while first < len(lines):
        last, size = first, len(lines[first])
        while last + 1 < len(lines) and size + 1 + len(lines[last + 1]) <= max_chars:
            last += 1
            size += 1 + len(lines[last])
        windows.append((first, last))
        if last == len(lines) - 1:
            break
        # Step back over the last lines of this window to overlap, but always move forward.
        next_first, overlap = last + 1, 0
        while next_first - 1 > first + 1 and overlap + len(lines[next_first - 1]) <= overlap_chars:
            next_first -= 1
            overlap += len(lines[next_first]) + 1
        first = next_first
    return windows
