"""VB6 files: designer header, module name, controls, event handlers and .vbp projects."""

from pathlib import Path

from legacylens.parsing.vb6 import is_event_handler, parse_vbp, vb6_code_view
from legacylens.parsing.vbscript import find_procedures

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "vb6"


def read(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def test_form_designer_header_is_blanked_and_lines_are_kept() -> None:
    source = read("FrmOrders.frm")

    view = vb6_code_view(source)

    assert len(view.lines) == len(source.split("\n"))
    assert all(not line.strip() for line in view.lines[:23])  # designer + Attribute lines
    assert view.lines[23] == "Option Explicit"


def test_form_module_name_and_controls() -> None:
    view = vb6_code_view(read("FrmOrders.frm"))

    assert view.module_name == "FrmOrders"
    assert view.controls == frozenset({"cmdsave", "txt_qty", "lvorders"})


def test_form_procedures_have_exact_lines() -> None:
    view = vb6_code_view(read("FrmOrders.frm"))

    procs = find_procedures(view.lines)

    assert [(p.name, p.start_line, p.end_line) for p in procs] == [
        ("Form_Load", 26, 28),
        ("cmdSave_Click", 30, 35),
        ("txt_Qty_KeyPress", 37, 39),
        ("LoadOrders", 41, 43),
    ]


def test_event_handlers_are_detected_by_control_name() -> None:
    controls = vb6_code_view(read("FrmOrders.frm")).controls

    assert is_event_handler("Form_Load", controls)
    assert is_event_handler("cmdSave_Click", controls)
    assert is_event_handler("txt_Qty_KeyPress", controls)  # control name with "_"
    assert not is_event_handler("LoadOrders", controls)
    assert not is_event_handler("Save_Click", controls)  # no control named "Save"


def test_class_header_and_member_attributes_are_blanked() -> None:
    view = vb6_code_view(read("CCustomer.cls"))

    procs = find_procedures(view.lines)

    assert view.module_name == "CCustomer"
    assert view.controls == frozenset()
    assert not view.lines[12].strip()  # "Attribute Name.VB_UserMemId = 0" inside the property
    assert [(p.name, p.proc_type, p.start_line, p.end_line) for p in procs] == [
        ("Name", "property_get", 12, 15),
        ("Class_Initialize", "sub", 17, 19),
    ]


def test_standard_module_without_header() -> None:
    view = vb6_code_view(read("ModDb.bas"))

    procs = find_procedures(view.lines)

    assert view.module_name == "ModDb"
    assert [(p.name, p.start_line, p.end_line) for p in procs] == [("OpenConnection", 6, 12)]


def test_vbp_lists_member_files() -> None:
    project = parse_vbp(read("Shop.vbp"))

    assert project.name == "Shop"
    assert project.startup == "FrmOrders"
    assert project.members == (
        "FrmOrders.frm",
        "ModDb.bas",
        "CCustomer.cls",
        "Report/RptOrders.Dsr",
    )
