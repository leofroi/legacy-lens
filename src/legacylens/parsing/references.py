"""Per-file facts used to build the dependency graph: includes, identifiers and SQL strings.

Nothing here is resolved against other files; `parsing.graph` does that.
"""

import re
from dataclasses import dataclass
from typing import Literal

from legacylens.parsing.vbscript import logical_lines

_INCLUDE = re.compile(r'<!--\s*#include\s+(file|virtual)\s*=\s*"([^"]+)"\s*-->', re.IGNORECASE)
_IDENTIFIER = re.compile(r"(?<![\w.])([a-z_]\w*)(?:\s*\.\s*([a-z_]\w*))?", re.IGNORECASE)
_ASSIGNMENT = re.compile(r"^(?:set\s+)?([a-z_]\w*)\s*=(?!=)\s*", re.IGNORECASE)
_STRING_LITERAL = re.compile(r'"((?:[^"]|"")*)"')
_BARE_NAME = re.compile(r"^\(?\s*([a-z_]\w*)\s*\)?$", re.IGNORECASE)
_SQL_START = re.compile(r"^\s*\(?\s*(select|insert|update|delete)\b", re.IGNORECASE)
# Statements that are not assignments only count when they look like a data access call
# (conn.Execute "...", rs.Open "...", RunQuery("...")), never Response.Write "...".
_DB_CALL = re.compile(r"\b\w*(execute|exec|open|query|sql)\w*\b", re.IGNORECASE)


@dataclass(frozen=True)
class IncludeRef:
    line: int
    mode: Literal["file", "virtual"]
    target: str


@dataclass(frozen=True)
class Operand:
    """One `&`-separated piece of a VBScript string expression."""

    kind: Literal["literal", "name", "other"]
    text: str
    """Literal: its value. Name: the identifier. Other: the raw expression."""


@dataclass(frozen=True)
class Assignment:
    target: str
    operands: list[Operand]


def find_includes(lines: list[str]) -> list[IncludeRef]:
    found: list[IncludeRef] = []
    for number, line in enumerate(lines, start=1):
        for match in _INCLUDE.finditer(line):
            mode = "file" if match.group(1).lower() == "file" else "virtual"
            found.append(IncludeRef(number, mode, match.group(2).strip()))
    return found


def identifier_refs(code_lines: list[str], start: int, end: int) -> set[tuple[str | None, str]]:
    """Lower-cased `(qualifier, name)` pairs used in lines start..end, outside strings and
    comments. `obj.Method` yields ("obj", "method"); a bare `Name` yields (None, "name")."""
    refs: set[tuple[str | None, str]] = set()
    for line in logical_lines(code_lines[start - 1 : end]):
        for code, _ in line.statements():
            for match in _IDENTIFIER.finditer(code):
                first, second = match.group(1).lower(), match.group(2)
                refs.add((first, second.lower()) if second else (None, first))
    return refs


def operands(expression: str, sanitized: str) -> list[Operand]:
    """Split an expression on `&` outside strings (positions come from `sanitized`)."""
    cuts = [i for i, char in enumerate(sanitized) if char == "&"]
    pieces = [
        expression[a + 1 : b] for a, b in zip([-1, *cuts], [*cuts, len(expression)], strict=True)
    ]
    result: list[Operand] = []
    for piece in pieces:
        literals = _STRING_LITERAL.findall(piece)
        if literals:
            text = "".join(value.replace('""', '"') for value in literals)
            result.append(Operand("literal", text))
        elif match := _BARE_NAME.match(piece.strip()):
            result.append(Operand("name", match.group(1)))
        else:
            result.append(Operand("other", piece.strip()))
    return result


def assignments(code_lines: list[str], start: int = 1, end: int | None = None) -> list[Assignment]:
    """`x = <expr>` statements (also `Set x = ...`, `Const x = ...`) in lines start..end."""
    found: list[Assignment] = []
    end = len(code_lines) if end is None else end
    for line in logical_lines(code_lines[start - 1 : end]):
        for code, original in line.statements():
            code, original = _strip_const(code, original)
            if match := _ASSIGNMENT.match(code):
                rhs = match.end()
                found.append(Assignment(match.group(1), operands(original[rhs:], code[rhs:])))
    return found


def _strip_const(code: str, original: str) -> tuple[str, str]:
    match = re.match(r"^(?:(?:public|private|dim)\s+)?const\s+", code, re.IGNORECASE)
    if match:
        return code[match.end() :], original[match.end() :]
    return code, original


def sql_candidates(code_lines: list[str], start: int, end: int) -> list[list[Operand]]:
    """String expressions in lines start..end that may hold SQL.

    `sql = "SELECT ..."` followed by `sql = sql & " FROM ..."` is accumulated into one
    candidate; other statements with string literals are candidates on their own.
    """
    candidates: list[list[Operand]] = []
    accumulated: dict[str, list[Operand]] = {}

    for line in logical_lines(code_lines[start - 1 : end]):
        for code, original in line.statements():
            match = _ASSIGNMENT.match(code)
            if not match:
                if _DB_CALL.search(code):
                    candidates.append(operands(original, code))
                continue
            target = match.group(1).lower()
            rhs = operands(original[match.end() :], code[match.end() :])
            if rhs and rhs[0].kind == "name" and rhs[0].text.lower() == target:
                accumulated.setdefault(target, []).extend(rhs[1:])
            else:
                if target in accumulated:
                    candidates.append(accumulated.pop(target))
                accumulated[target] = rhs

    candidates.extend(accumulated.values())
    return [c for c in candidates if _starts_like_sql(c)]


def _starts_like_sql(candidate: list[Operand]) -> bool:
    """The first non-empty literal must start with a SQL verb (rules out "<select ...>")."""
    first = next((op for op in candidate if op.kind == "literal" and op.text.strip()), None)
    return first is not None and bool(_SQL_START.match(first.text))
