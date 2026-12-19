"""Every citation in an answer is checked against the index and the fragments that were sent."""

import pytest

from legacylens.generation.citations import Citation, verify_citations
from legacylens.retrieval.vector import Chunk

# Path -> last line, as read from the index.
INDEX = {
    "Forms/frmLogin.frm": 120,
    "Forms/FrmUser.frm": 952,
    "orders.asp": 80,
    "admin/orders.asp": 60,
    "admin/config.asp": 50,
    "shop/config.asp": 40,
    "Old Reports/Sales Report.asp": 90,
}


def chunk(path: str, start: int, end: int, kind: str = "procedure") -> Chunk:
    return Chunk(
        source="window" if kind == "window" else "unit",
        id=1,
        path=path,
        start_line=start,
        end_line=end,
        kind=kind,
        name=None,
        content="Sub X()\nEnd Sub",
        score=0.9,
    )


def verify_one(answer: str, *chunks: Chunk) -> Citation:
    (citation,) = verify_citations(answer, chunks, INDEX)
    return citation


def test_citation_of_a_sent_fragment_is_verified() -> None:
    citation = verify_one("Saved here [orders.asp:10-30].", chunk("orders.asp", 10, 30))

    assert citation == Citation(
        cited_path="orders.asp",
        path="orders.asp",
        start_line=10,
        end_line=30,
        status="verified",
        normalized=False,
    )


@pytest.mark.parametrize("cited", ["orders.asp:12-15", "orders.asp:12"])
def test_narrower_range_inside_a_fragment_is_verified(cited: str) -> None:
    assert verify_one(f"[{cited}]", chunk("orders.asp", 10, 30)).status == "verified"


def test_range_across_two_contiguous_fragments_is_verified() -> None:
    chunks = [chunk("orders.asp", 10, 30), chunk("orders.asp", 31, 50)]

    assert verify_one("[orders.asp:25-40]", *chunks).status == "verified"


def test_range_across_a_gap_between_fragments_is_not_in_context() -> None:
    chunks = [chunk("orders.asp", 10, 20), chunk("orders.asp", 31, 50)]

    assert verify_one("[orders.asp:15-40]", *chunks).status == "not_in_context"


def test_made_up_path_is_invalid() -> None:
    citation = verify_one("[payments.asp:1-5]", chunk("orders.asp", 10, 30))

    assert (citation.status, citation.path, citation.normalized) == ("invalid", None, False)
    assert citation.cited_path == "payments.asp"


def test_shortened_path_with_one_match_is_normalized() -> None:
    citation = verify_one("[frmLogin.frm:92-115]", chunk("Forms/frmLogin.frm", 92, 115))

    assert citation.cited_path == "frmLogin.frm"
    assert citation.path == "Forms/frmLogin.frm"
    assert (citation.status, citation.normalized) == ("verified", True)


def test_normalized_path_can_still_be_out_of_context() -> None:
    citation = verify_one("[FrmUser.frm:1-5]", chunk("Forms/frmLogin.frm", 92, 115))

    assert (citation.status, citation.normalized) == ("not_in_context", True)


def test_shortened_path_with_several_matches_is_invalid() -> None:
    # Invalid even if only one of the candidates was sent: the citation does not say which.
    citation = verify_one("[config.asp:1-5]", chunk("admin/config.asp", 1, 50))

    assert (citation.status, citation.path, citation.normalized) == ("invalid", None, False)


def test_exact_path_wins_over_longer_paths_that_end_the_same() -> None:
    citation = verify_one("[orders.asp:10-12]", chunk("orders.asp", 10, 30))

    assert (citation.path, citation.normalized) == ("orders.asp", False)


def test_only_whole_path_segments_match() -> None:
    assert verify_one("[Login.frm:92-115]").status == "invalid"


def test_case_and_backslashes_are_normalized() -> None:
    citation = verify_one(r"[forms\FRMLOGIN.frm:92-115]", chunk("Forms/frmLogin.frm", 92, 115))

    assert citation.path == "Forms/frmLogin.frm"
    assert (citation.status, citation.normalized) == ("verified", True)


def test_indexed_unit_that_was_not_sent_is_not_in_context() -> None:
    citation = verify_one("[admin/orders.asp:1-20]", chunk("orders.asp", 10, 30))

    assert citation.status == "not_in_context"


def test_range_that_leaves_the_unit_is_not_in_context() -> None:
    assert verify_one("[orders.asp:10-45]", chunk("orders.asp", 10, 30)).status == "not_in_context"


@pytest.mark.parametrize("lines", ["10-81", "81", "0-5", "30-10"])
def test_lines_that_do_not_exist_are_invalid(lines: str) -> None:
    citation = verify_one(f"[orders.asp:{lines}]", chunk("orders.asp", 10, 30))

    assert (citation.status, citation.path) == ("invalid", "orders.asp")


def test_file_summary_does_not_verify_lines_of_code() -> None:
    # A summary spans the whole file but only holds a description of it.
    summary = chunk("orders.asp", 1, 80, kind="file_summary")

    assert verify_one("[orders.asp:10-20]", summary).status == "not_in_context"
    assert verify_one("[orders.asp:1-80]", summary).status == "verified"


@pytest.mark.parametrize("kind", ["procedure", "window", "file_summary"])
def test_citation_without_lines_is_verified_by_any_fragment_of_the_file(kind: str) -> None:
    # It only claims the file, so any fragment of it backs the claim; the missing lines
    # tell the reader that the citation is less precise.
    citation = verify_one("[orders.asp]", chunk("orders.asp", 10, 30, kind=kind))

    assert citation.status == "verified"
    assert (citation.start_line, citation.end_line) == (None, None)


def test_citation_without_lines_of_a_file_that_was_not_sent() -> None:
    sent = chunk("orders.asp", 10, 30)

    assert verify_one("[Forms/FrmUser.frm]", sent).status == "not_in_context"
    assert verify_one("[payments.asp]", sent).status == "invalid"


@pytest.mark.parametrize(
    ("cited", "normalized"),
    [
        ("Old Reports/Sales Report.asp:5-9", False),
        ("Sales Report.asp:5-9", True),
        ("Old Reports/Sales Report.asp", False),
    ],
)
def test_paths_with_spaces(cited: str, normalized: bool) -> None:
    citation = verify_one(f"See [{cited}].", chunk("Old Reports/Sales Report.asp", 1, 20))

    assert citation.path == "Old Reports/Sales Report.asp"
    assert (citation.status, citation.normalized) == ("verified", normalized)


def test_several_citations_in_one_pair_of_brackets() -> None:
    answer = "[orders.asp:10-12, 20; Forms/frmLogin.frm:92-115]"

    citations = verify_citations(answer, [chunk("orders.asp", 10, 30)], INDEX)

    assert [(c.path, c.start_line, c.end_line, c.status) for c in citations] == [
        ("orders.asp", 10, 12, "verified"),
        ("orders.asp", 20, 20, "verified"),
        ("Forms/frmLogin.frm", 92, 115, "not_in_context"),
    ]


def test_header_copied_with_its_label_is_a_citation() -> None:
    citation = verify_one("[orders.asp:10-30 (procedure Save)]", chunk("orders.asp", 10, 30))

    assert (citation.path, citation.status) == ("orders.asp", "verified")


def test_repeated_citations_are_reported_once() -> None:
    answer = "[orders.asp:10-12] and again [orders.asp:10-12]"

    assert len(verify_citations(answer, [], INDEX)) == 1


@pytest.mark.parametrize(
    "answer", ["It is in orders.asp.", "See fragment [1].", "Uses rs[0] and [Orders] [1, 2].", ""]
)
def test_answer_without_citations(answer: str) -> None:
    assert verify_citations(answer, [chunk("orders.asp", 10, 30)], INDEX) == []
