"""Resolve per-file references into a repository-wide dependency graph (DESIGN.md §4.3)."""

import itertools
import posixpath
import re
from collections import defaultdict
from dataclasses import dataclass, replace

from legacylens.parsing.models import Edge, EdgeType, ParsedFile, UnitKind, UnitRef
from legacylens.parsing.references import (
    Operand,
    assignments,
    find_includes,
    identifier_refs,
    sql_candidates,
)

SAME_FILE_CONFIDENCE = 1.0
VISIBLE_CONFIDENCE = 0.9
"""Callee found through #include (ASP) or in the same .vbp project (VB6)."""
REPO_CONFIDENCE = 0.6
"""Callee found only somewhere else in the repo."""

MAX_CONSTANT_VALUES = 4
MAX_SQL_VARIANTS = 8

_PROCEDURE_KINDS = frozenset({UnitKind.PROCEDURE, UnitKind.FORM_EVENT})
# A name followed by "?" was cut by an unknown value ("FORUM_" & x): it is not a table.
_NAME = r"\[?([a-z_][\w]*)\]?(?:\.\[?([a-z_][\w]*)\]?)?(?![?\w])"
_INSERT = re.compile(rf"\binsert\s+into\s+{_NAME}", re.IGNORECASE)
_UPDATE = re.compile(rf"\bupdate\s+{_NAME}\s+set\b", re.IGNORECASE)
# The table must end the statement or be followed by WHERE ("delete this topic?" is prose).
_DELETE = re.compile(rf"\bdelete\s+(?:from\s+)?{_NAME}(?=\s*(?:where\b|;|\)|$))", re.IGNORECASE)
_FROM = re.compile(r"\bfrom\s+", re.IGNORECASE)
_JOIN = re.compile(rf"\bjoin\s+{_NAME}", re.IGNORECASE)
_TABLE_AT = re.compile(rf"{_NAME}(?:\s+(?:as\s+)?([a-z_]\w*))?\s*", re.IGNORECASE)
_SELECT = re.compile(r"\bselect\b", re.IGNORECASE)
_SQL_KEYWORDS = frozenset(
    [
        "where",
        "inner",
        "left",
        "right",
        "outer",
        "full",
        "cross",
        "join",
        "on",
        "group",
        "order",
        "having",
        "union",
        "set",
        "values",
        "limit",
        "with",
        "select",
        "from",
    ]  # fmt: skip
)


@dataclass(frozen=True)
class RepoGraph:
    files: list[ParsedFile]
    """The same files, with includes and tables added to each file_summary."""
    edges: list[Edge]
    unresolved_includes: list[tuple[str, int, str]]
    """(file, line, target) for includes / project members not found in the repo."""


def build_graph(files: list[ParsedFile]) -> RepoGraph:
    by_path = {f.path.lower(): f for f in files}
    edges: list[Edge] = []
    unresolved: list[tuple[str, int, str]] = []

    direct_includes: dict[str, list[str]] = {}
    include_targets: dict[str, list[str]] = {}
    for parsed in files:
        targets, raw = _resolve_includes(parsed, by_path, unresolved)
        direct_includes[parsed.path] = targets
        include_targets[parsed.path] = raw
        for target in targets:
            edges.append(Edge(UnitRef(parsed.path, 0), EdgeType.INCLUDES, dst=UnitRef(target, 0)))

    visible = _visible_files(files, direct_includes)
    edges.extend(_call_edges(files, visible))
    constants = _constants(files)
    table_edges = _table_edges(files, constants)
    edges.extend(table_edges)

    enriched = [_enrich_summary(f, include_targets[f.path], table_edges) for f in files]
    return RepoGraph(enriched, edges, unresolved)


# --- includes -------------------------------------------------------------------------


def _resolve_includes(
    parsed: ParsedFile,
    by_path: dict[str, ParsedFile],
    unresolved: list[tuple[str, int, str]],
) -> tuple[list[str], list[str]]:
    """Returns (resolved repo paths, raw targets as written)."""
    directory = posixpath.dirname(parsed.path)
    resolved: list[str] = []
    raw: list[str] = []

    if parsed.project_members:
        refs = [
            (_line_of(parsed.lines, member), posixpath.join(directory, member), member)
            for member in parsed.project_members
        ]
    else:
        refs = []
        for include in find_includes(parsed.lines):
            raw.append(include.target)
            if include.mode == "virtual":
                candidate = include.target.lstrip("/")
            else:
                candidate = posixpath.join(directory, include.target)
            refs.append((include.line, candidate, include.target))

    for line, candidate, written in refs:
        normalized = posixpath.normpath(candidate.replace("\\", "/"))
        target = by_path.get(normalized.lower())
        if target is None or normalized.startswith(".."):
            unresolved.append((parsed.path, line, written))
        elif target.path not in resolved:
            resolved.append(target.path)
    return resolved, raw


def _line_of(lines: list[str], member: str) -> int:
    for number, line in enumerate(lines, start=1):
        if member in line.replace("\\", "/"):
            return number
    return 0


def _visible_files(
    files: list[ParsedFile], direct_includes: dict[str, list[str]]
) -> dict[str, set[str]]:
    """Files whose procedures a file can call without a repo-wide guess: transitive
    #includes for ASP, the other members of the same .vbp project(s) for VB6."""
    visible: dict[str, set[str]] = defaultdict(set)
    for parsed in files:
        if parsed.project_members:
            members = set(direct_includes[parsed.path])
            for member in members:
                visible[member] |= members - {member}
            continue
        seen: set[str] = set()
        stack = list(direct_includes[parsed.path])
        while stack:
            current = stack.pop()
            if current not in seen and current != parsed.path:
                seen.add(current)
                stack.extend(direct_includes.get(current, []))
        visible[parsed.path] |= seen
    return visible


# --- calls ----------------------------------------------------------------------------


def _bare_name(unit_name: str) -> str:
    return unit_name.rsplit(".", 1)[-1].lower()


def _call_edges(files: list[ParsedFile], visible: dict[str, set[str]]) -> list[Edge]:
    procedures: dict[str, list[UnitRef]] = defaultdict(list)
    modules: dict[str, str] = {}
    for parsed in files:
        if parsed.module_name and not parsed.project_members:
            modules[parsed.module_name.lower()] = parsed.path
        for index, unit in enumerate(parsed.units):
            if unit.kind in _PROCEDURE_KINDS and unit.part in (None, 1):
                procedures[_bare_name(unit.name)].append(UnitRef(parsed.path, index))

    edges: list[Edge] = []
    for parsed in files:
        for index, unit in enumerate(parsed.units):
            if unit.kind is UnitKind.FILE_SUMMARY:
                continue
            own_name = _bare_name(unit.name) if unit.kind in _PROCEDURE_KINDS else None
            targets: dict[UnitRef, float] = {}
            for qualifier, name in identifier_refs(
                parsed.code_lines, unit.start_line, unit.end_line
            ):
                if qualifier is None and name == own_name:
                    continue  # `MyFunc = value` sets the return value; recursion is not tracked
                candidates = procedures.get(name, [])
                if qualifier is not None:
                    module_path = modules.get(qualifier)
                    resolved = [c for c in candidates if c.path == module_path]
                    found = [(c, SAME_FILE_CONFIDENCE) for c in resolved]
                else:
                    found = _rank(candidates, parsed.path, visible[parsed.path])
                for target, confidence in found:
                    targets[target] = max(confidence, targets.get(target, 0.0))
            src = UnitRef(parsed.path, index)
            edges.extend(
                Edge(src, EdgeType.CALLS, dst=target, confidence=confidence)
                for target, confidence in targets.items()
            )
    return edges


def _rank(candidates: list[UnitRef], path: str, visible: set[str]) -> list[tuple[UnitRef, float]]:
    """Closest tier wins: same file, then visible files, then the whole repo. Ambiguous
    names split the tier's confidence among the candidates."""
    for tier, confidence in (
        ([c for c in candidates if c.path == path], SAME_FILE_CONFIDENCE),
        ([c for c in candidates if c.path in visible], VISIBLE_CONFIDENCE),
        (candidates, REPO_CONFIDENCE),
    ):
        if tier:
            return [(c, confidence / len(tier)) for c in tier]
    return []


# --- tables ---------------------------------------------------------------------------


def _constants(files: list[ParsedFile]) -> dict[str, set[str]]:
    """Variables whose every assignment in the repo is a string built from literals and
    other constants (e.g. `strTablePrefix = "FORUM_"`). A variable assigned in many places
    still counts if it only ever takes a few distinct values (`strActivePrefix` is set in
    ~20 pages, always to "FORUM_" or "FORUM_A_")."""
    assigned: dict[str, list[list[Operand]]] = defaultdict(list)
    for parsed in files:
        for assignment in assignments(parsed.code_lines):
            assigned[assignment.target.lower()].append(assignment.operands)
    return _resolve_constants(assigned, {})


def _local_constants(
    parsed: ParsedFile, start: int, end: int, repo_constants: dict[str, set[str]]
) -> dict[str, set[str]]:
    """Repo constants plus variables that only take literal values inside one unit
    (`namaTabel = "supplier"` in a VB6 event handler). Local values win."""
    assigned: dict[str, list[list[Operand]]] = defaultdict(list)
    for assignment in assignments(parsed.code_lines, start, end):
        assigned[assignment.target.lower()].append(assignment.operands)
    return _resolve_constants(assigned, repo_constants)


def _resolve_constants(
    assigned: dict[str, list[list[Operand]]], known: dict[str, set[str]]
) -> dict[str, set[str]]:
    """Fixed point over `assigned`, starting from `known` (names in `assigned` override)."""
    constants = {name: values for name, values in known.items() if name not in assigned}
    for _ in range(5):  # fixed point: prefixes built from other prefixes
        changed = False
        for name, expressions in assigned.items():
            if name in constants:
                continue
            values: set[str] = set()
            for expression in expressions:
                options = _operand_options(expression, constants, strict=True)
                if options is None:
                    break
                values.update("".join(combo) for combo in itertools.product(*options))
            else:
                if 0 < len(values) <= MAX_CONSTANT_VALUES:
                    constants[name] = values
                    changed = True
        if not changed:
            break
    return constants


def _operand_options(
    expression: list[Operand], constants: dict[str, set[str]], strict: bool
) -> list[list[str]] | None:
    options: list[list[str]] = []
    for operand in expression:
        if operand.kind == "literal":
            options.append([operand.text])
        elif operand.kind == "name" and operand.text.lower() in constants:
            options.append(sorted(constants[operand.text.lower()]))
        elif strict:
            return None
        elif operand.kind == "name" and operand.text.lower().endswith("prefix"):
            options.append([""])  # unknown table prefix: keep the base table name
        else:
            options.append(["?"])
    return options


def _table_edges(files: list[ParsedFile], constants: dict[str, set[str]]) -> list[Edge]:
    edges: list[Edge] = []
    for parsed in files:
        for index, unit in enumerate(parsed.units):
            if unit.kind is UnitKind.FILE_SUMMARY:
                continue
            found: dict[tuple[str, EdgeType], float] = {}
            candidates = sql_candidates(parsed.code_lines, unit.start_line, unit.end_line)
            if not candidates:
                continue
            scope = _local_constants(parsed, unit.start_line, unit.end_line, constants)
            for candidate in candidates:
                for key, confidence in _tables_in_candidate(candidate, scope).items():
                    found[key] = max(confidence, found.get(key, 0.0))
            src = UnitRef(parsed.path, index)
            edges.extend(
                Edge(src, edge_type, dst_table=table, confidence=confidence)
                for (table, edge_type), confidence in found.items()
            )
    return edges


def _tables_in_candidate(
    candidate: list[Operand], constants: dict[str, set[str]]
) -> dict[tuple[str, EdgeType], float]:
    options = _operand_options(candidate, constants, strict=False)
    assert options is not None
    variants = list(itertools.islice(itertools.product(*options), MAX_SQL_VARIANTS))
    weight = 1 / len(variants)
    found: dict[tuple[str, EdgeType], float] = defaultdict(float)
    for variant in variants:
        for key in set(tables_in_sql("".join(variant))):
            found[key] += weight
    return found


def tables_in_sql(sql: str) -> list[tuple[str, EdgeType]]:
    """Tables read and written by one SQL statement (case as written)."""
    found: list[tuple[str, EdgeType]] = []
    remaining = sql
    for pattern in (_INSERT, _UPDATE, _DELETE):
        for match in pattern.finditer(sql):
            found.append((_table_name(match), EdgeType.WRITES_TABLE))
            remaining = remaining.replace(match.group(0), " " * len(match.group(0)), 1)

    if _SELECT.search(remaining):
        for match in _FROM.finditer(remaining):
            found.extend((t, EdgeType.READS_TABLE) for t in _table_list(remaining, match.end()))
        for match in _JOIN.finditer(remaining):
            found.append((_table_name(match), EdgeType.READS_TABLE))
    return [(table, kind) for table, kind in found if table.lower() not in _SQL_KEYWORDS]


def _table_name(match: re.Match[str]) -> str:
    """For `schema.table` keep the table."""
    return match.group(2) or match.group(1)


def _table_list(sql: str, position: int) -> list[str]:
    """`FROM a x, b AS y WHERE ...` -> ["a", "b"]."""
    tables: list[str] = []
    while match := _TABLE_AT.match(sql, position):
        tables.append(_table_name(match))
        alias = match.group(3)
        if alias and alias.lower() in _SQL_KEYWORDS:
            break
        position = match.end()
        if sql[position : position + 1] != ",":
            break
        position += 1
        while sql[position : position + 1].isspace():
            position += 1
    return tables


# --- summaries ------------------------------------------------------------------------


def _enrich_summary(
    parsed: ParsedFile, include_targets: list[str], table_edges: list[Edge]
) -> ParsedFile:
    lines = [parsed.units[0].content]
    if include_targets:
        lines.append("Includes: " + ", ".join(include_targets))
    for label, edge_type in (
        ("Tables read", EdgeType.READS_TABLE),
        ("Tables written", EdgeType.WRITES_TABLE),
    ):
        tables = {
            e.dst_table
            for e in table_edges
            if e.src.path == parsed.path and e.edge_type is edge_type and e.dst_table
        }
        if tables:
            lines.append(f"{label}: " + ", ".join(sorted(tables, key=str.lower)))
    summary = replace(parsed.units[0], content="\n".join(lines))
    return replace(parsed, units=[summary, *parsed.units[1:]])
