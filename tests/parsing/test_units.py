"""Turning parsed files into code units."""

from pathlib import Path

from legacylens.parsing.files import parse_file
from legacylens.parsing.models import CodeUnit, Language, UnitKind
from legacylens.parsing.units import line_windows, split_large_unit

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


def parse_fixture(relative: str):
    return parse_file(relative, (FIXTURES / relative).read_text(encoding="utf-8"))


def summary(units: list[CodeUnit]) -> list[tuple[str, str, int, int]]:
    return [(u.kind.value, u.name, u.start_line, u.end_line) for u in units]


def test_asp_units_in_line_order() -> None:
    parsed = parse_fixture("asp/orders.asp")

    assert parsed is not None
    assert parsed.language is Language.VBSCRIPT_ASP
    assert summary(parsed.units) == [
        ("file_summary", "orders.asp", 1, 35),
        ("asp_block", "page_block_1", 6, 7),
        ("procedure", "GetDiscount", 9, 14),
        ("procedure", "WriteRow", 16, 20),
        ("asp_block", "page_block_2", 23, 25),
        ("procedure", "Footer", 28, 28),
        ("procedure", "Version", 29, 32),
    ]


def test_unit_content_is_the_raw_source_lines() -> None:
    parsed = parse_fixture("asp/orders.asp")
    assert parsed is not None
    units = {u.name: u for u in parsed.units}

    assert units["WriteRow"].content.splitlines()[0] == "Private Sub WriteRow(name, _"
    assert units["WriteRow"].content.splitlines()[-1] == "End Sub"
    assert (
        units["page_block_2"].content.splitlines()[1].strip()
        == '<tr><td><%= row("name") %></td></tr>'
    )
    assert units["GetDiscount"].signature == "Function GetDiscount(customerId, ByVal pct)"


def test_asp_file_summary_lists_procedures() -> None:
    parsed = parse_fixture("asp/orders.asp")
    assert parsed is not None

    content = parsed.units[0].content

    assert "File: asp/orders.asp (Classic ASP)" in content
    assert "Procedures: GetDiscount, WriteRow, Footer, Version" in content


def test_nearby_top_level_fragments_form_one_block() -> None:
    source = '<%\nDim a, b, c\na = Request("a")\n%>\n<p>x</p>\n<% If a = "" Then %>\n'

    parsed = parse_file("page.asp", source)

    assert parsed is not None
    assert summary(parsed.units)[1:] == [("asp_block", "page_block_1", 2, 6)]


def test_isolated_control_flow_fragment_merges_with_neighbor_block() -> None:
    html = "<p>filler</p>\n" * 12
    source = f'<% x = Request("a") %>\n{html}<% End If %>\n'

    parsed = parse_file("page.asp", source)

    assert parsed is not None
    assert summary(parsed.units)[1:] == [("asp_block", "page_block_1", 1, 14)]


def test_far_apart_top_level_code_makes_separate_blocks() -> None:
    html = "<p>filler</p>\n" * 12
    source = f'<% x = Request("a") %>\n{html}<% y = Request("b") %>\n'

    parsed = parse_file("page.asp", source)

    assert parsed is not None
    assert summary(parsed.units)[1:] == [
        ("asp_block", "page_block_1", 1, 1),
        ("asp_block", "page_block_2", 14, 14),
    ]


def test_form_units_distinguish_events_from_procedures() -> None:
    parsed = parse_fixture("vb6/FrmOrders.frm")

    assert parsed is not None
    assert parsed.language is Language.VB6
    assert summary(parsed.units) == [
        ("file_summary", "FrmOrders.frm", 1, 43),
        ("form_event", "Form_Load", 26, 28),
        ("form_event", "cmdSave_Click", 30, 35),
        ("form_event", "txt_Qty_KeyPress", 37, 39),
        ("procedure", "LoadOrders", 41, 43),
    ]


def test_class_methods_are_procedures_not_events() -> None:
    parsed = parse_fixture("vb6/CCustomer.cls")

    assert parsed is not None
    kinds = {u.name: u.kind for u in parsed.units}
    assert kinds["Class_Initialize"] is UnitKind.PROCEDURE


def test_vb6_summary_includes_module_name_and_declarations() -> None:
    parsed = parse_fixture("vb6/ModDb.bas")
    assert parsed is not None

    content = parsed.units[0].content

    assert "Module: ModDb" in content
    assert "Public conn As ADODB.Connection" in content


def test_vbp_is_summary_only_and_lists_members() -> None:
    parsed = parse_fixture("vb6/Shop.vbp")

    assert parsed is not None
    assert [u.kind for u in parsed.units] == [UnitKind.FILE_SUMMARY]
    assert parsed.project_members == (
        "FrmOrders.frm",
        "ModDb.bas",
        "CCustomer.cls",
        "Report/RptOrders.Dsr",
    )


def test_unsupported_extensions_are_skipped() -> None:
    assert parse_file("Report/RptOrders.Dsr", "VERSION 5.00") is None
    assert parse_file("logo.gif", "") is None


def test_extension_match_is_case_insensitive() -> None:
    assert parse_file("INC_FUNC.ASP", "<% x = 1 %>") is not None


def test_large_unit_is_split_with_overlap_and_keeps_signature() -> None:
    lines = [f"    x{i} = {i}  ' {'padding ' * 5}" for i in range(1, 101)]
    unit = CodeUnit(
        kind=UnitKind.PROCEDURE,
        name="Big",
        signature="Sub Big()",
        start_line=10,
        end_line=109,
        content="\n".join(lines),
    )

    parts = split_large_unit(unit, max_tokens=500, overlap_tokens=50)

    assert len(parts) > 1
    assert [p.part for p in parts] == list(range(1, len(parts) + 1))
    assert all(p.name == "Big" and p.signature == "Sub Big()" for p in parts)
    assert parts[0].start_line == 10
    assert parts[-1].end_line == 109
    for previous, current in zip(parts, parts[1:], strict=False):
        assert current.start_line <= previous.end_line  # overlap
        assert current.start_line > previous.start_line  # progress
    for p in parts:
        assert p.content == "\n".join(lines[p.start_line - 10 : p.end_line - 9])
        assert len(p.content) / 4 <= 500


def test_small_unit_is_not_split() -> None:
    unit = CodeUnit(UnitKind.PROCEDURE, "Small", 1, 3, "Sub Small()\nEnd Sub")

    assert split_large_unit(unit, max_tokens=500, overlap_tokens=50) == [unit]


def test_line_windows_cover_every_line_with_overlap() -> None:
    lines = [f"line {i:03}" for i in range(100)]  # 8 chars each, about 2 tokens

    windows = line_windows(lines, max_tokens=50, overlap_tokens=10)

    assert windows[0][0] == 0
    assert windows[-1][1] == 99
    for (_, previous_last), (first, _) in zip(windows, windows[1:], strict=False):
        assert first <= previous_last  # overlaps the previous window
        assert first > 0
    assert all(len("\n".join(lines[a : b + 1])) <= 50 * 4 for a, b in windows)


def test_a_line_longer_than_the_window_is_a_window_of_its_own() -> None:
    lines = ["short", "x" * 1000, "short"]

    assert line_windows(lines, max_tokens=50, overlap_tokens=10) == [(0, 0), (1, 1), (2, 2)]
