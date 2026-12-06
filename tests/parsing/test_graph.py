"""Repository-level dependency graph: includes, calls and SQL tables."""

from pathlib import Path

import pytest

from legacylens.parsing.files import parse_file
from legacylens.parsing.graph import RepoGraph, build_graph, tables_in_sql
from legacylens.parsing.models import EdgeType, ParsedFile
from legacylens.parsing.references import sql_candidates

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


def parse_repo(root: Path) -> list[ParsedFile]:
    files = []
    for path in sorted(root.rglob("*")):
        if path.is_file():
            parsed = parse_file(path.relative_to(root).as_posix(), path.read_text("utf-8"))
            if parsed is not None:
                files.append(parsed)
    return files


def described(graph: RepoGraph, edge_type: EdgeType) -> set[tuple[str, str, float]]:
    units = {f.path: f.units for f in graph.files}
    result = set()
    for edge in graph.edges:
        if edge.edge_type is not edge_type:
            continue
        src = f"{edge.src.path}#{units[edge.src.path][edge.src.index].name}"
        if edge.dst is not None:
            dst = f"{edge.dst.path}#{units[edge.dst.path][edge.dst.index].name}"
        else:
            assert edge.dst_table is not None
            dst = edge.dst_table
        result.add((src, dst, round(edge.confidence, 2)))
    return result


@pytest.fixture(scope="module")
def asp_graph() -> RepoGraph:
    return build_graph(parse_repo(FIXTURES / "asp"))


@pytest.fixture(scope="module")
def vb6_graph() -> RepoGraph:
    return build_graph(parse_repo(FIXTURES / "vb6"))


# --- includes -----------------------------------------------------------------


def test_includes_resolve_file_and_virtual_paths(asp_graph: RepoGraph) -> None:
    assert described(asp_graph, EdgeType.INCLUDES) == {
        ("orders.asp#orders.asp", "inc_db.asp#inc_db.asp", 1.0),
        ("admin/report.asp#report.asp", "inc_db.asp#inc_db.asp", 1.0),
    }


def test_missing_include_is_reported(asp_graph: RepoGraph) -> None:
    assert asp_graph.unresolved_includes == [("admin/report.asp", 2, "../missing.asp")]


def test_vbp_members_are_includes(vb6_graph: RepoGraph) -> None:
    assert described(vb6_graph, EdgeType.INCLUDES) == {
        ("Shop.vbp#Shop.vbp", "FrmOrders.frm#FrmOrders.frm", 1.0),
        ("Shop.vbp#Shop.vbp", "ModDb.bas#ModDb.bas", 1.0),
        ("Shop.vbp#Shop.vbp", "CCustomer.cls#CCustomer.cls", 1.0),
    }
    assert vb6_graph.unresolved_includes == [("Shop.vbp", 5, "Report/RptOrders.Dsr")]


# --- calls --------------------------------------------------------------------


def test_calls_prefer_same_file_then_includes_then_repo(asp_graph: RepoGraph) -> None:
    assert described(asp_graph, EdgeType.CALLS) == {
        # same file
        ("inc_db.asp#LoadCustomer", "inc_db.asp#OpenDb", 1.0),
        # through the include, with and without parentheses / Call
        ("admin/report.asp#page_block_1", "inc_db.asp#LoadCustomer", 0.9),
        ("admin/report.asp#page_block_1", "inc_db.asp#SaveOrder", 0.9),
        # not visible through includes and ambiguous in the repo: split confidence
        ("admin/report.asp#page_block_1", "util_a.asp#FormatMoney", 0.3),
        ("admin/report.asp#page_block_1", "util_b.asp#FormatMoney", 0.3),
    }


def test_function_return_assignment_is_not_a_self_call(asp_graph: RepoGraph) -> None:
    sources = {src for src, _, _ in described(asp_graph, EdgeType.CALLS)}

    assert "util_a.asp#FormatMoney" not in sources


def test_vb6_calls_between_handlers_and_procedures(vb6_graph: RepoGraph) -> None:
    assert described(vb6_graph, EdgeType.CALLS) == {
        ("FrmOrders.frm#Form_Load", "FrmOrders.frm#LoadOrders", 1.0),
        ("FrmOrders.frm#txt_Qty_KeyPress", "FrmOrders.frm#cmdSave_Click", 1.0),
    }


# --- tables -------------------------------------------------------------------


def test_reads_resolve_prefixes_and_comma_joins(asp_graph: RepoGraph) -> None:
    assert described(asp_graph, EdgeType.READS_TABLE) == {
        ("inc_db.asp#LoadCustomer", "SHOP_CUSTOMERS", 1.0),
        ("inc_db.asp#LoadCustomer", "SHOP_ORDERS", 1.0),
    }


def test_writes_include_insert_update_and_delete(asp_graph: RepoGraph) -> None:
    assert described(asp_graph, EdgeType.WRITES_TABLE) == {
        ("inc_db.asp#SaveOrder", "SHOP_ORDERS", 1.0),
        ("inc_db.asp#SaveOrder", "SHOP_CUSTOMERS", 1.0),
        # strActivePrefix has two possible values: one edge per value
        ("admin/report.asp#page_block_1", "SHOP_A_ORDERS", 0.5),
        ("admin/report.asp#page_block_1", "SHOP_ORDERS", 0.5),
    }


def test_vb6_tables(vb6_graph: RepoGraph) -> None:
    assert described(vb6_graph, EdgeType.READS_TABLE) == {
        ("FrmOrders.frm#LoadOrders", "orders", 1.0)
    }
    assert described(vb6_graph, EdgeType.WRITES_TABLE) == {
        ("FrmOrders.frm#cmdSave_Click", "orders", 1.0)
    }


def test_from_in_plain_text_is_not_a_table() -> None:
    parsed = parse_file("p.asp", '<% Response.Write "Orders from last week" %>')
    assert parsed is not None

    graph = build_graph([parsed])

    assert not graph.edges


def test_sql_candidates_accumulate_a_variable() -> None:
    code = [
        'sql = "SELECT a"',
        'sql = sql & " FROM T"',
        'rs.Open "UPDATE U SET x = 1", conn',
    ]

    texts = [[op.text for op in c] for c in sql_candidates(code, 1, 3)]

    assert ["UPDATE U SET x = 1"] in texts
    assert ["SELECT a", " FROM T"] in texts


# --- summaries ------------------------------------------------------------------


def test_file_summaries_list_includes_and_tables(asp_graph: RepoGraph) -> None:
    summaries = {f.path: f.units[0].content for f in asp_graph.files}

    assert "Includes: /inc_db.asp, ../missing.asp" in summaries["admin/report.asp"]
    assert "Tables read: SHOP_CUSTOMERS, SHOP_ORDERS" in summaries["inc_db.asp"]
    assert "Tables written: SHOP_CUSTOMERS, SHOP_ORDERS" in summaries["inc_db.asp"]


@pytest.mark.parametrize(
    "text",
    [
        'Response.Write "<select name=""topic"">"',
        'Response.Write "Delete this topic? It will be removed from the archive"',
        'Response.Write "Please update your profile and set a password"',
        'Response.Write "Select a forum from the list"',
    ],
)
def test_html_and_prose_with_sql_words_are_not_sql(text: str) -> None:
    parsed = parse_file("p.asp", f"<% {text} %>")
    assert parsed is not None

    assert not build_graph([parsed]).edges


def test_table_name_cut_by_unknown_value_is_dropped() -> None:
    parsed = parse_file("p.asp", '<% sql = "SELECT * FROM FORUM_" & strTableName %>')
    assert parsed is not None

    assert not build_graph([parsed]).edges


@pytest.mark.parametrize(
    ("sql", "expected"),
    [
        ("SELECT * FROM a, b x WHERE a.id = x.id", [("a", "reads"), ("b", "reads")]),
        (
            "select m.name from dbo.Members m inner join Posts p on p.mid = m.id",
            [("Members", "reads"), ("Posts", "reads")],
        ),
        (
            "DELETE FROM Orders WHERE id IN (SELECT id FROM Old)",
            [("Orders", "writes"), ("Old", "reads")],
        ),
        ("INSERT INTO Log (msg) SELECT msg FROM Queue", [("Log", "writes"), ("Queue", "reads")]),
        ("UPDATE [Users] SET name = 'x'", [("Users", "writes")]),
    ],
)
def test_tables_in_sql(sql: str, expected: list[tuple[str, str]]) -> None:
    names = {EdgeType.READS_TABLE: "reads", EdgeType.WRITES_TABLE: "writes"}

    found = [(table, names[kind]) for table, kind in tables_in_sql(sql)]

    assert sorted(found) == sorted(expected)


def test_table_name_in_a_local_variable_is_resolved_within_the_unit() -> None:
    source = (
        "Private Sub cmdEdit_Click()\n"
        '    namaTabel = "supplier"\n'
        '    sql = "UPDATE " & namaTabel & " SET nama = \'x\'"\n'
        "    conn.Execute sql\n"
        "End Sub\n"
        "Private Sub cmdHapus_Click()\n"
        '    namaTabel = "kategori"\n'
        '    conn.Execute "DELETE FROM " & namaTabel & " WHERE id = 1"\n'
        "End Sub\n"
    )
    parsed = parse_file("Frm.frm", source)
    assert parsed is not None

    graph = build_graph([parsed])

    assert described(graph, EdgeType.WRITES_TABLE) == {
        ("Frm.frm#cmdEdit_Click", "supplier", 1.0),
        ("Frm.frm#cmdHapus_Click", "kategori", 1.0),
    }
