"""Mask secrets before code is stored, embedded or sent to an LLM (DESIGN.md §4.4).

Every rule replaces text inside a single line, so line numbers (and citations) never move.
Rules are deliberately simple and covered by tests; they err on the side of masking.
"""

import re
from dataclasses import dataclass

REDACTED = "***REDACTED***"

_STRING_LITERAL = re.compile(r'"((?:[^"\n]|"")*)"')
# Inside a string literal: Password=..., pwd=... up to ";" or the end of the literal. The key
# must not be part of a longer word, so a SQL column like M_PASSWORD = '...' is left alone.
_CONNECTION_PASSWORD = re.compile(
    r"(?<![\w])((?:password|pwd)\s*=\s*)([^;\s][^;]*?)(\s*(?:;|$))", re.IGNORECASE
)
# strPassword = "x", objMail.Password = "x", Const API_KEY = "x"
_SECRET_ASSIGNMENT = re.compile(
    r"(\b\w*(?:password|passwd|pwd|secret|api_?key|token)\w*\s*=\s*\")((?:[^\"\n]|\"\")+)(\")",
    re.IGNORECASE,
)
# Long literals that look like API keys: letters (both cases) and digits mixed. Hex digests
# (SHA-256 constants) are single-case, so they do not match.
_TOKEN_LITERAL = re.compile(r"\"([A-Za-z0-9_\-+/=]{32,})\"")


@dataclass(frozen=True)
class MaskResult:
    text: str
    count: int


def mask_secrets(text: str) -> MaskResult:
    count = 0

    def connection(match: re.Match[str]) -> str:
        nonlocal count
        count += 1
        return f"{match.group(1)}{REDACTED}{match.group(3)}"

    def literal(match: re.Match[str]) -> str:
        return '"' + _CONNECTION_PASSWORD.sub(connection, match.group(1)) + '"'

    def assignment(match: re.Match[str]) -> str:
        nonlocal count
        if match.group(2) == REDACTED:
            return match.group(0)
        count += 1
        return f"{match.group(1)}{REDACTED}{match.group(3)}"

    def token(match: re.Match[str]) -> str:
        nonlocal count
        if not _looks_like_key(match.group(1)):
            return match.group(0)
        count += 1
        return f'"{REDACTED}"'

    text = _STRING_LITERAL.sub(literal, text)
    text = _SECRET_ASSIGNMENT.sub(assignment, text)
    text = _TOKEN_LITERAL.sub(token, text)
    return MaskResult(text, count)


def _looks_like_key(value: str) -> bool:
    mixed = (
        any(c.isupper() for c in value)
        and any(c.islower() for c in value)
        and any(c.isdigit() for c in value)
    )
    return mixed and not _has_sequence(value)


def _has_sequence(value: str, length: int = 6) -> bool:
    """True for alphabet tables such as "ABCDEFGH...": real keys have no long runs."""
    run = 1
    for previous, current in zip(value, value[1:], strict=False):
        run = run + 1 if ord(current) == ord(previous) + 1 else 1
        if run >= length:
            return True
    return False
