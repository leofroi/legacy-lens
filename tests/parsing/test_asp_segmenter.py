"""The ASP segmenter keeps only server-side VBScript, preserving line and column positions."""

from legacylens.parsing.asp import server_code_view


def lines(text: str) -> list[str]:
    return [line.rstrip() for line in server_code_view(text).split("\n")]


def test_html_is_blanked_and_line_count_is_preserved() -> None:
    source = "<html>\n<body>\n<% x = 1 %>\n</body>\n</html>\n"

    view = server_code_view(source)

    assert len(view) == len(source)
    assert view.count("\n") == source.count("\n")
    assert lines(source) == ["", "", "   x = 1 :", "", "", ""]


def test_multiline_block_keeps_code_on_original_lines() -> None:
    source = "<p>hi</p>\n<%\nDim a\na = 2\n%>\n<p>bye</p>"

    assert lines(source) == ["", "", "Dim a", "a = 2", ":", ""]


def test_two_blocks_on_one_line_are_separated_as_statements() -> None:
    source = "<% If ok Then %><b>yes</b><% End If %>"

    code = lines(source)[0]

    assert code.split() == ["If", "ok", "Then", ":", "End", "If", ":"]


def test_directive_is_dropped() -> None:
    source = '<%@ Language="VBScript" %>\n<% Option Explicit %>'

    assert lines(source) == ["", "   Option Explicit :"]


def test_output_expression_keeps_the_expression() -> None:
    source = "<td><%= FormatName(user) %></td>"

    assert lines(source)[0].strip() == "FormatName(user) :"


def test_crlf_is_normalized() -> None:
    source = "<%\r\nx = 1\r\n%>\r\n"

    assert lines(source) == ["", "x = 1", ":", ""]


def test_server_vbscript_script_tag_is_code() -> None:
    source = (
        '<script language="VBScript" runat="server">\n'
        "Function Twice(n)\n"
        "  Twice = n * 2\n"
        "End Function\n"
        "</script>\n"
    )

    assert lines(source) == ["", "Function Twice(n)", "  Twice = n * 2", "End Function", "", ""]


def test_server_jscript_script_tag_is_ignored() -> None:
    source = '<script language="JScript" runat="server">\nfunction f() { return 1; }\n</script>'

    assert lines(source) == ["", "", ""]


def test_client_script_is_html_but_embedded_asp_is_code() -> None:
    source = "<script>\nvar total = <%= Total() %>;\n</script>"

    code = lines(source)

    assert code[0] == ""
    assert code[1].strip() == "Total() :"
    assert code[2] == ""


def test_unclosed_block_runs_to_end_of_file() -> None:
    source = "<p>x</p>\n<%\nSub Foo()\nEnd Sub"

    assert lines(source) == ["", "", "Sub Foo()", "End Sub"]


def test_closing_tag_inside_string_ends_the_block_like_iis_does() -> None:
    # IIS ends the block at the first "%>", even inside a string literal.
    source = '<% s = "50%> off" %>'

    assert lines(source)[0].strip() == 's = "50:'
