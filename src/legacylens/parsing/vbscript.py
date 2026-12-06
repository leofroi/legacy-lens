"""Line-based state machine for VBScript / VB6 procedures.

Input is a list of code lines (line N of the file is `lines[N - 1]`): the ASP
code view from `parsing.asp`, or the code section of a VB6 file. VBScript has
no multi-line strings, so each physical line can be sanitized on its own; line
continuations (`_`) are joined afterwards into logical lines.
"""

import re
from dataclasses import dataclass
from typing import Literal, cast

ProcType = Literal["sub", "function", "property_get", "property_let", "property_set"]
Scope = Literal["public", "private", "friend"]

_REM = re.compile(r"rem(\s|$)", re.IGNORECASE)
_PROC_START = re.compile(
    r"^(?:(public|private|friend)\s+)?(?:default\s+)?(?:static\s+)?"
    r"(sub|function|property\s+(?:get|let|set))\s+([a-z_]\w*)",
    re.IGNORECASE,
)
_PROC_END = re.compile(r"^end\s+(sub|function|property)\b", re.IGNORECASE)
_CLASS_START = re.compile(r"^(?:(?:public|private)\s+)?class\s+([a-z_]\w*)", re.IGNORECASE)
_CLASS_END = re.compile(r"^end\s+class\b", re.IGNORECASE)
_COMMENT_LINE = re.compile(r"^\s*('|rem(\s|$))", re.IGNORECASE)


@dataclass(frozen=True)
class SanitizedLine:
    code: str
    """Same length as the input up to the comment: string contents blanked, comment removed."""
    without_comment: str
    """Original text with only the comment removed (string contents kept)."""
    continues: bool
    """True if the line ends with a ` _` continuation (the `_` is blanked in both fields)."""


@dataclass(frozen=True)
class LogicalLine:
    start: int
    end: int
    code: str
    without_comment: str

    def statements(self) -> list[tuple[str, str]]:
        """Split on `:` (outside strings). Returns (sanitized, original) pairs, stripped."""
        result: list[tuple[str, str]] = []
        begin = 0
        for i, char in enumerate(self.code + ":"):
            if char == ":":
                segment = self.code[begin:i]
                # Trim both texts by the same amount so character positions keep matching.
                left = begin + len(segment) - len(segment.lstrip())
                right = begin + len(segment.rstrip())
                if right > left:
                    result.append((self.code[left:right], self.without_comment[left:right]))
                begin = i + 1
        return result


@dataclass(frozen=True)
class ProcedureSpan:
    name: str
    proc_type: ProcType
    scope: Scope | None
    class_name: str | None
    signature: str
    start_line: int
    """First line of the unit, including comment lines directly above the declaration."""
    declaration_line: int
    end_line: int

    @property
    def qualified_name(self) -> str:
        return f"{self.class_name}.{self.name}" if self.class_name else self.name


def sanitize_line(line: str) -> SanitizedLine:
    code: list[str] = []
    in_string = False
    statement_start = True
    comment_at = len(line)

    i = 0
    while i < len(line):
        char = line[i]
        if in_string:
            if char == '"' and line[i + 1 : i + 2] == '"':
                code.append("  ")  # escaped quote inside a string
                i += 2
                continue
            code.append('"' if char == '"' else " ")
            in_string = char != '"'
        elif char == '"':
            code.append('"')
            in_string = True
            statement_start = False
        elif char == "'" or (statement_start and _REM.match(line, i)):
            comment_at = i
            break
        else:
            code.append(char)
            if char == ":":
                statement_start = True
            elif not char.isspace():
                statement_start = False
        i += 1

    sanitized = "".join(code)
    original = line[:comment_at]
    stripped = sanitized.rstrip()
    continues = stripped == "_" or stripped.endswith((" _", "\t_"))
    if continues:
        cut = len(stripped) - 1
        sanitized = sanitized[:cut] + " " + sanitized[cut + 1 :]
        original = original[:cut] + " " + original[cut + 1 :]
    return SanitizedLine(sanitized, original, continues)


def logical_lines(lines: list[str]) -> list[LogicalLine]:
    result: list[LogicalLine] = []
    start: int | None = None
    code_parts: list[str] = []
    original_parts: list[str] = []

    for number, line in enumerate(lines, start=1):
        sanitized = sanitize_line(line)
        if start is None:
            start = number
        code_parts.append(sanitized.code)
        original_parts.append(sanitized.without_comment)
        if not sanitized.continues:
            code = " ".join(code_parts)
            if code.strip():
                result.append(LogicalLine(start, number, code, " ".join(original_parts)))
            start, code_parts, original_parts = None, [], []

    if start is not None and "".join(code_parts).strip():
        last = len(lines)
        result.append(LogicalLine(start, last, " ".join(code_parts), " ".join(original_parts)))
    return result


def find_procedures(lines: list[str]) -> list[ProcedureSpan]:
    procedures: list[ProcedureSpan] = []
    open_proc: _OpenProcedure | None = None
    current_class: str | None = None
    last_code_line = 0

    for logical in logical_lines(lines):
        for code, original in logical.statements():
            start = _PROC_START.match(code)
            if open_proc is not None and _PROC_END.match(code):
                procedures.append(open_proc.close(logical.end))
                open_proc = None
            elif start:
                if open_proc is not None:
                    # Missing "End Sub": close at the last code line before this one.
                    procedures.append(open_proc.close(last_code_line))
                open_proc = _OpenProcedure.from_match(
                    start, original, current_class, logical.start, lines
                )
            elif open_proc is None and (match := _CLASS_START.match(code)):
                current_class = match.group(1)
            elif open_proc is None and _CLASS_END.match(code):
                current_class = None
        last_code_line = logical.end

    if open_proc is not None:
        procedures.append(open_proc.close(last_code_line))
    return procedures


@dataclass(frozen=True)
class _OpenProcedure:
    name: str
    proc_type: ProcType
    scope: Scope | None
    class_name: str | None
    signature: str
    start_line: int
    declaration_line: int

    @classmethod
    def from_match(
        cls,
        match: re.Match[str],
        original: str,
        class_name: str | None,
        declaration_line: int,
        lines: list[str],
    ) -> _OpenProcedure:
        scope, keyword, name = match.groups()
        return cls(
            name=name,
            proc_type=cast(ProcType, "_".join(keyword.lower().split())),
            scope=cast(Scope, scope.lower()) if scope else None,
            class_name=class_name,
            signature=" ".join(original.split()),
            start_line=_first_comment_line(lines, declaration_line),
            declaration_line=declaration_line,
        )

    def close(self, end_line: int) -> ProcedureSpan:
        return ProcedureSpan(**vars(self), end_line=end_line)


def _first_comment_line(lines: list[str], declaration_line: int) -> int:
    """Walk up over comment-only lines directly above the declaration (its doc comment)."""
    start = declaration_line
    while start > 1 and _COMMENT_LINE.match(lines[start - 2]):
        start -= 1
    return start
