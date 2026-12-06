from legacylens.generation.prompt import build_prompt, extract_citations
from legacylens.retrieval.vector import Chunk


def chunk(path: str, start: int, end: int, name: str = "SaveOrder") -> Chunk:
    return Chunk(
        source="unit",
        id=1,
        path=path,
        start_line=start,
        end_line=end,
        kind="procedure",
        name=name,
        content="Sub SaveOrder()\nEnd Sub",
        score=0.9,
    )


def test_prompt_numbers_fragments_with_their_location() -> None:
    prompt = build_prompt("Where are orders saved?", [chunk("inc_db.asp", 18, 22)])

    assert prompt.startswith("Code fragments:\n\n[1] inc_db.asp:18-22 (procedure SaveOrder)\n")
    assert "```vb\nSub SaveOrder()\nEnd Sub\n```" in prompt
    assert prompt.endswith("Question: Where are orders saved?")


def test_citations_are_checked_against_the_retrieved_fragments() -> None:
    chunks = [chunk("admin/report.asp", 10, 30)]
    answer = (
        "It is saved in [admin/report.asp:12-15] and [admin/report.asp:12-15], "
        "see also [admin/report.asp:40] and [other.asp:1-2]. Not a citation: [1]."
    )

    citations = extract_citations(answer, chunks)

    assert [(c.path, c.start_line, c.end_line, c.in_context) for c in citations] == [
        ("admin/report.asp", 12, 15, True),
        ("admin/report.asp", 40, 40, False),
        ("other.asp", 1, 2, False),
    ]
