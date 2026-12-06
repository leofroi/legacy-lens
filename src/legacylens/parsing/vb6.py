"""VB6 source files (.frm, .ctl, .cls, .bas) and project files (.vbp).

Forms, user controls and classes start with a designer/properties header
(`VERSION ...`, `Begin ... End`) followed by `Attribute` lines and then code.
`vb6_code_view` blanks everything that is not code, keeping line numbers, so
the VBScript state machine can run on it unchanged.
"""

import re
from dataclasses import dataclass

from legacylens.parsing.text import normalize_newlines

_BEGIN = re.compile(r"^begin(\s|$)", re.IGNORECASE)
_END = re.compile(r"^end$", re.IGNORECASE)
_CONTROL = re.compile(r"^begin\s+[\w.]+\s+(\w+)", re.IGNORECASE)
_ATTRIBUTE = re.compile(r"^attribute\s", re.IGNORECASE)
_MODULE_NAME = re.compile(r'^attribute\s+vb_name\s*=\s*"([^"]+)"', re.IGNORECASE)
_VBP_MEMBER = re.compile(r"^(form|module|class|usercontrol|designer|propertypage)=(.+)$", re.I)
_VBP_VALUE = re.compile(r'^(name|startup)="?([^"]*)"?$', re.IGNORECASE)

# Objects whose events are handled as "<Object>_<Event>" without being a declared control.
_IMPLICIT_OBJECTS = frozenset({"form", "mdiform", "usercontrol"})


@dataclass(frozen=True)
class Vb6CodeView:
    lines: list[str]
    module_name: str | None
    controls: frozenset[str]
    """Lower-cased names of the controls declared in the designer header."""


@dataclass(frozen=True)
class VbpProject:
    name: str | None
    startup: str | None
    members: tuple[str, ...]
    """Member file paths, relative to the .vbp, with forward slashes."""


def vb6_code_view(source: str) -> Vb6CodeView:
    lines = normalize_newlines(source).split("\n")
    code = list(lines)
    controls: set[str] = set()
    module_name: str | None = None

    header_end = 0
    if lines and lines[0].strip().upper().startswith("VERSION"):
        header_end = _designer_header_end(lines, controls)

    for index, line in enumerate(lines):
        stripped = line.strip()
        if index < header_end:
            code[index] = ""
        elif _ATTRIBUTE.match(stripped):
            if match := _MODULE_NAME.match(stripped):
                module_name = match.group(1)
            code[index] = ""

    return Vb6CodeView(code, module_name, frozenset(controls))


def _designer_header_end(lines: list[str], controls: set[str]) -> int:
    """Index of the first line after the top-level Begin/End block (BEGIN/END in classes)."""
    depth = 0
    for index, line in enumerate(lines):
        stripped = line.strip()
        if _BEGIN.match(stripped):
            depth += 1
            # depth 1 is the form/control itself; nested Begin blocks are its controls.
            if depth > 1 and (match := _CONTROL.match(stripped)):
                controls.add(match.group(1).lower())
        elif _END.match(stripped):
            depth -= 1
            if depth == 0:
                return index + 1
    return len(lines)


def is_event_handler(procedure_name: str, controls: frozenset[str]) -> bool:
    """True for `<Object>_<Event>` where Object is a declared control or the form itself.

    Every "_" position is tried, because control names may contain "_" (`txt_Qty_KeyPress`).
    """
    name = procedure_name.lower()
    for i, char in enumerate(name):
        if char == "_" and 0 < i < len(name) - 1:
            owner = name[:i]
            if owner in controls or owner in _IMPLICIT_OBJECTS:
                return True
    return False


def parse_vbp(source: str) -> VbpProject:
    name: str | None = None
    startup: str | None = None
    members: list[str] = []
    for raw in normalize_newlines(source).split("\n"):
        line = raw.strip()
        if match := _VBP_MEMBER.match(line):
            # "Module=ModDb; ModDb.bas" (name; path) or "Form=FrmOrders.frm" (path only).
            value = match.group(2).split(";")[-1].strip()
            members.append(value.replace("\\", "/"))
        elif match := _VBP_VALUE.match(line):
            key, value = match.group(1).lower(), match.group(2)
            if key == "name":
                name = value
            else:
                startup = value
    return VbpProject(name, startup, tuple(members))
