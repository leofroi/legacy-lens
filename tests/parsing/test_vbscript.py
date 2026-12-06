"""Procedure detection with the line-based VBScript state machine."""

from pathlib import Path

from legacylens.parsing.asp import server_code_view
from legacylens.parsing.vbscript import find_procedures, logical_lines, sanitize_line

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


def code_lines(text: str) -> list[str]:
    return text.split("\n")


def asp_procedures(name: str):
    source = (FIXTURES / "asp" / name).read_text(encoding="utf-8")
    return find_procedures(server_code_view(source).split("\n"))


# --- sanitizing -------------------------------------------------------------


def test_sanitize_blanks_string_contents_and_drops_comments() -> None:
    line = 'x = "End Sub" & y \' trailing comment'

    sanitized = sanitize_line(line)

    assert sanitized.code.rstrip() == 'x = "       " & y'
    assert sanitized.without_comment.rstrip() == 'x = "End Sub" & y'
    assert not sanitized.continues


def test_sanitize_handles_escaped_quotes() -> None:
    sanitized = sanitize_line('s = "say ""hi""" \' done')

    # 'say ""hi""' is 10 characters between the outer quotes.
    assert sanitized.code.rstrip() == 's = "' + " " * 10 + '"'


def test_sanitize_detects_rem_comment_only_at_statement_start() -> None:
    assert sanitize_line("Rem Sub Foo()").code.strip() == ""
    assert sanitize_line("x = 1 : Rem note").code.rstrip() == "x = 1 :"
    assert sanitize_line("remaining = 1").code.strip() == "remaining = 1"


def test_sanitize_detects_line_continuation() -> None:
    sanitized = sanitize_line('sql = "SELECT *" & _')

    assert sanitized.continues
    assert "_" not in sanitized.code


def test_underscore_inside_identifier_is_not_a_continuation() -> None:
    assert not sanitize_line("x = my_var").continues
    assert not sanitize_line('x = "a _"').continues


def test_logical_lines_join_continuations_and_keep_line_span() -> None:
    lines = code_lines("a = 1 + _\n    2\nb = 3")

    result = logical_lines(lines)

    assert [(ll.start, ll.end) for ll in result] == [(1, 2), (3, 3)]
    assert " ".join(result[0].code.split()) == "a = 1 + 2"


# --- procedures --------------------------------------------------------------


def test_finds_sub_and_function_with_exact_lines() -> None:
    lines = code_lines("Sub A()\n  x = 1\nEnd Sub\n\nFunction B(n)\n  B = n\nEnd Function")

    procs = find_procedures(lines)

    assert [(p.name, p.proc_type, p.start_line, p.end_line) for p in procs] == [
        ("A", "sub", 1, 3),
        ("B", "function", 5, 7),
    ]


def test_end_keywords_are_case_insensitive_and_exit_does_not_close() -> None:
    lines = code_lines("SUB a()\n  exit sub\nend sub")

    (proc,) = find_procedures(lines)

    assert (proc.start_line, proc.end_line) == (1, 3)


def test_declare_is_not_a_block() -> None:
    lines = code_lines(
        'Private Declare Function GetTickCount Lib "kernel32" () As Long\nPublic Sub Run()\nEnd Sub'
    )

    procs = find_procedures(lines)

    assert [p.name for p in procs] == ["Run"]
    assert procs[0].start_line == 2


def test_scope_static_and_property_kinds() -> None:
    lines = code_lines(
        "Public Static Function Counter()\nEnd Function\n"
        "Private Property Let Name(v)\nEnd Property\n"
        "Friend Property Set Conn(c)\nEnd Property"
    )

    procs = find_procedures(lines)

    assert [(p.name, p.proc_type, p.scope) for p in procs] == [
        ("Counter", "function", "public"),
        ("Name", "property_let", "private"),
        ("Conn", "property_set", "friend"),
    ]


def test_methods_inside_class_know_their_class() -> None:
    lines = code_lines(
        "Class Cart\n  Public Sub Add(item)\n  End Sub\nEnd Class\nSub Free()\nEnd Sub"
    )

    procs = find_procedures(lines)

    assert [(p.name, p.class_name, p.qualified_name) for p in procs] == [
        ("Add", "Cart", "Cart.Add"),
        ("Free", None, "Free"),
    ]


def test_missing_end_closes_at_next_procedure_and_at_eof() -> None:
    lines = code_lines("Sub A()\n  x = 1\nSub B()\n  y = 2\n")

    procs = find_procedures(lines)

    assert [(p.name, p.start_line, p.end_line) for p in procs] == [("A", 1, 2), ("B", 3, 4)]


def test_asp_fixture_procedures() -> None:
    procs = asp_procedures("orders.asp")

    assert [(p.name, p.proc_type, p.start_line, p.end_line) for p in procs] == [
        ("GetDiscount", "function", 9, 14),  # includes the two comment lines above
        ("WriteRow", "sub", 16, 20),
        ("Footer", "sub", 28, 28),  # one-line Sub with ':' separators
        ("Version", "property_get", 29, 32),  # the Rem line right above counts as its comment
    ]


def test_signature_is_the_declaration_with_continuations_joined() -> None:
    procs = asp_procedures("orders.asp")

    signatures = {p.name: p.signature for p in procs}

    assert signatures["GetDiscount"] == "Function GetDiscount(customerId, ByVal pct)"
    assert signatures["WriteRow"] == "Private Sub WriteRow(name, amount)"
    assert procs[0].declaration_line == 11
