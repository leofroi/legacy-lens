from legacylens.generation.prompt import (
    SYSTEM_PROMPT,
    build_prompt,
    estimate_prompt_tokens,
    extract_citations,
    fit_to_budget,
)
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


def sized_chunk(number: int, chars: int) -> Chunk:
    return Chunk(
        source="unit",
        id=number,
        path=f"file{number}.asp",
        start_line=1,
        end_line=10,
        kind="procedure",
        name=f"Proc{number}",
        content="x" * chars,
        score=1.0 - number / 10,
    )


def test_fragments_are_kept_in_rank_order_until_the_budget_is_full() -> None:
    chunks = [sized_chunk(n, 3000) for n in range(1, 5)]  # ~1,000 estimated tokens each
    one = estimate_prompt_tokens(SYSTEM_PROMPT + build_prompt("Where?", chunks[:1]))

    kept = fit_to_budget("Where?", chunks, budget_tokens=one + 1100)

    assert [c.id for c in kept] == [1, 2]


def test_a_smaller_fragment_after_the_cut_is_not_promoted() -> None:
    chunks = [sized_chunk(1, 3000), sized_chunk(2, 9000), sized_chunk(3, 30)]
    one = estimate_prompt_tokens(SYSTEM_PROMPT + build_prompt("Where?", chunks[:1]))

    kept = fit_to_budget("Where?", chunks, budget_tokens=one + 1100)

    assert [c.id for c in kept] == [1]


def test_everything_fits_in_a_large_budget() -> None:
    chunks = [sized_chunk(n, 300) for n in range(1, 4)]

    assert fit_to_budget("Where?", chunks, budget_tokens=100_000) == chunks


def test_prompt_estimate_is_conservative_for_code() -> None:
    # Measured with qwen2.5-coder on the sample repos: 2.9 to 3.7 characters per token.
    assert estimate_prompt_tokens("x" * 3000) == 1000
