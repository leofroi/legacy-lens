"""Retrieval metrics (DESIGN.md §8.2), with one hit rule for every chunking strategy."""

from collections.abc import Sequence
from dataclasses import dataclass
from math import log2

from legacylens.eval.golden import Target
from legacylens.parsing.models import UnitKind
from legacylens.retrieval.vector import Chunk

MIN_OVERLAP = 0.5
"""Share of the shorter range (chunk or unit) that must overlap to count as a hit. Windows
have no unit names, so hits are decided by lines; touching a line or two is not a hit."""


@dataclass(frozen=True)
class Scores:
    recall_at_5: float
    recall_at_10: float
    mrr: float
    ndcg_at_10: float


def covers(chunk: Chunk, target: Target) -> bool:
    if chunk.path != target.path:
        return False
    if chunk.kind == UnitKind.FILE_SUMMARY:
        # It spans the whole file but holds a description, not the code of its procedures.
        return f"{chunk.path}#{chunk.name}" == target.unit_id
    overlap = min(chunk.end_line, target.end_line) - max(chunk.start_line, target.start_line) + 1
    shorter = min(
        chunk.end_line - chunk.start_line + 1,
        target.end_line - target.start_line + 1,
    )
    return overlap / shorter >= MIN_OVERLAP


def first_hits(chunks: Sequence[Chunk], targets: Sequence[Target]) -> list[int | None]:
    """Rank (from 1) of the first chunk that covers each target, None if there is none."""
    return [
        next((rank for rank, chunk in enumerate(chunks, 1) if covers(chunk, target)), None)
        for target in targets
    ]


def score_question(hits: Sequence[int | None]) -> Scores:
    """Scores from the rank of each relevant unit. A unit counts once, at its first hit, so
    several parts of the same unit do not add up."""
    found = [rank for rank in hits if rank is not None]
    ideal = sum(1 / log2(rank + 1) for rank in range(1, min(len(hits), 10) + 1))
    gain = sum(1 / log2(rank + 1) for rank in found if rank <= 10)
    return Scores(
        recall_at_5=sum(rank <= 5 for rank in found) / len(hits),
        recall_at_10=sum(rank <= 10 for rank in found) / len(hits),
        mrr=1 / min(found) if found else 0.0,
        # One window can cover two units at the same rank and beat the ideal: cap it.
        ndcg_at_10=min(1.0, gain / ideal),
    )


def mean_scores(scores: Sequence[Scores]) -> Scores:
    n = len(scores)
    return Scores(
        recall_at_5=sum(s.recall_at_5 for s in scores) / n,
        recall_at_10=sum(s.recall_at_10 for s in scores) / n,
        mrr=sum(s.mrr for s in scores) / n,
        ndcg_at_10=sum(s.ndcg_at_10 for s in scores) / n,
    )
