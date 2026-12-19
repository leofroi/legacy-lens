"""Prompt with numbered, located fragments, cut to the model's context budget."""

from collections.abc import Sequence

from legacylens.retrieval.vector import Chunk

SYSTEM_PROMPT = """\
You answer questions about a legacy Classic ASP / VB6 codebase. You only know the numbered \
code fragments given with each question.

Rules:
- Base every statement on the fragments. If they do not contain the answer, say that you \
found no evidence in the code; do not guess.
- Cite the fragment behind each claim with its location in square brackets, as written in \
its header, for example [orders.asp:10-25]. You may cite a narrower line range inside a \
fragment.
- Answer in the language of the question. Be concise."""

REFUSAL_ANSWER = "The model declined to answer this question."


def build_prompt(question: str, chunks: Sequence[Chunk]) -> str:
    fragments = []
    for number, chunk in enumerate(chunks, 1):
        label = "window" if chunk.source == "window" else f"{chunk.kind} {chunk.name or ''}"
        fragments.append(
            f"[{number}] {chunk.location} ({label.strip()})\n```vb\n{chunk.content}\n```"
        )
    return "Code fragments:\n\n" + "\n\n".join(fragments) + f"\n\nQuestion: {question}"


PROMPT_CHARS_PER_TOKEN = 3
"""Characters per token for prompt budgeting. Measured with qwen2.5-coder on the sample repos:
2.9 to 3.7, so 3 errs on the safe side (the parser's estimate of 4 is only for sizing units)."""


def estimate_prompt_tokens(text: str) -> int:
    return -(-len(text) // PROMPT_CHARS_PER_TOKEN)


def fit_to_budget(question: str, chunks: Sequence[Chunk], budget_tokens: int) -> list[Chunk]:
    """Keep fragments in rank order while the whole prompt (system included) fits the budget.

    Stops at the first fragment that does not fit, so a less relevant fragment never takes
    the place of a more relevant one. A server that receives a longer prompt may truncate
    it silently (Ollama does), dropping text from the middle instead of the least relevant.
    """
    kept: list[Chunk] = []
    for chunk in chunks:
        prompt = SYSTEM_PROMPT + build_prompt(question, [*kept, chunk])
        if estimate_prompt_tokens(prompt) > budget_tokens:
            break
        kept.append(chunk)
    return kept
