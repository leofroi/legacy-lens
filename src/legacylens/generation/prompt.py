"""Prompt with numbered, located fragments, and the citations found in the answer.

Full citation verification (do the cited lines exist and say what the answer claims?) comes
with the evaluation in stage 3; here a citation is only checked against what was retrieved.
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass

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

_CITATION = re.compile(r"\[([^\[\]\s:]+):(\d+)(?:-(\d+))?\]")


@dataclass(frozen=True)
class Citation:
    path: str
    start_line: int
    end_line: int
    in_context: bool
    """True if the cited lines fall inside a fragment that was sent to the model."""


def build_prompt(question: str, chunks: Sequence[Chunk]) -> str:
    fragments = []
    for number, chunk in enumerate(chunks, 1):
        label = "window" if chunk.source == "window" else f"{chunk.kind} {chunk.name or ''}"
        fragments.append(
            f"[{number}] {chunk.location} ({label.strip()})\n```vb\n{chunk.content}\n```"
        )
    return "Code fragments:\n\n" + "\n\n".join(fragments) + f"\n\nQuestion: {question}"


def extract_citations(answer: str, chunks: Sequence[Chunk]) -> list[Citation]:
    citations: list[Citation] = []
    seen: set[tuple[str, int, int]] = set()
    for match in _CITATION.finditer(answer):
        path, start = match.group(1), int(match.group(2))
        end = int(match.group(3) or start)
        if (path, start, end) in seen:
            continue
        seen.add((path, start, end))
        in_context = any(
            c.path == path and c.start_line <= start <= end <= c.end_line for c in chunks
        )
        citations.append(Citation(path, start, end, in_context))
    return citations
