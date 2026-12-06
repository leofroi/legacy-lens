"""Small text helpers shared by the parsers."""

import re

_NOT_NEWLINE = re.compile(r"[^\n]")


def normalize_newlines(text: str) -> str:
    """CRLF and lone CR become LF, so line N is always `text.split("\\n")[N - 1]`."""
    return text.replace("\r\n", "\n").replace("\r", "\n")


def blank(text: str) -> str:
    """Replace every character except newlines with a space (keeps line/column positions)."""
    return _NOT_NEWLINE.sub(" ", text)
