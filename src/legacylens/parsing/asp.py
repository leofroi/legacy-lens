"""Separate server-side VBScript from HTML in Classic ASP pages.

The result is a "code view": a string with the same lines and columns as the
(newline-normalized) source, where everything that is not server-side VBScript
is replaced by spaces. Downstream parsers work line by line on this view and
the line numbers they report are the line numbers of the original file.
"""

import re

from legacylens.parsing.text import blank, normalize_newlines

_SCRIPT_OPEN = re.compile(r"<script\b[^>]*>", re.IGNORECASE)
_SCRIPT_CLOSE = re.compile(r"</script\s*>", re.IGNORECASE)
_RUNAT_SERVER = re.compile(r"\brunat\s*=\s*[\"']?server\b", re.IGNORECASE)
_VBSCRIPT_LANGUAGE = re.compile(r"\b(language|type)\s*=\s*[\"']?[^\"'>]*vbscript", re.IGNORECASE)

# "%>" becomes ": " so that two blocks on one line read as two statements.
_BLOCK_END = ": "


def server_code_view(source: str) -> str:
    """Return the server-code view of an ASP page (see module docstring).

    Client-side <script> tags are plain HTML here, but <% %> inside them is still code.
    """
    text = normalize_newlines(source)
    server_scripts = [m for m in _SCRIPT_OPEN.finditer(text) if _RUNAT_SERVER.search(m.group(0))]
    out: list[str] = []
    pos = 0
    while pos < len(text):
        block_start = text.find("<%", pos)
        script = next((m for m in server_scripts if m.start() >= pos), None)

        if block_start == -1 and script is None:
            out.append(blank(text[pos:]))
            break

        if script is not None and (block_start == -1 or script.start() < block_start):
            out.append(blank(text[pos : script.start()]))
            pos = _consume_server_script(text, script, out)
        else:
            out.append(blank(text[pos:block_start]))
            pos = _consume_block(text, block_start, out)

    return "".join(out)


def _consume_block(text: str, start: int, out: list[str]) -> int:
    """Handle `<% ... %>`, `<%= ... %>` and `<%@ ... %>` starting at `start`."""
    end = text.find("%>", start + 2)
    body_end = len(text) if end == -1 else end
    after = len(text) if end == -1 else end + 2

    marker = text[start + 2 : start + 3]
    if marker == "@":
        # Page directive (<%@ Language="VBScript" %>): not code.
        out.append(blank(text[start:after]))
        return after

    prefix_len = 3 if marker == "=" else 2
    out.append(" " * prefix_len)
    out.append(text[start + prefix_len : body_end])
    if end != -1:
        out.append(_BLOCK_END)
    return after


def _consume_server_script(text: str, open_tag: re.Match[str], out: list[str]) -> int:
    """Handle `<script runat="server">`. Only VBScript bodies are kept as code."""
    close = _SCRIPT_CLOSE.search(text, open_tag.end())
    body_end = len(text) if close is None else close.start()
    after = len(text) if close is None else close.end()

    out.append(blank(open_tag.group(0)))
    body = text[open_tag.end() : body_end]
    out.append(body if _VBSCRIPT_LANGUAGE.search(open_tag.group(0)) else blank(body))
    if close is not None:
        out.append(blank(close.group(0)))
    return after
