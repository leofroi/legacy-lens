"""Retrieval metrics on hand-computed cases."""

from math import log2

import pytest

from legacylens.eval.golden import Target
from legacylens.eval.metrics import covers, first_hits, score_question
from legacylens.retrieval.vector import Chunk


def target(start: int, end: int, path: str = "a.asp", name: str = "Proc") -> Target:
    return Target(f"{path}#{name}", path, start, end)


def chunk(
    start: int,
    end: int,
    path: str = "a.asp",
    kind: str = "window",
    name: str | None = None,
) -> Chunk:
    source = "window" if kind == "window" else "unit"
    return Chunk(source, 1, path, start, end, kind, name, "code", 0.5)


@pytest.mark.parametrize(
    ("lines", "expected"),
    [
        ((10, 29), True),  # the unit itself
        ((1, 100), True),  # a window that contains the unit
        ((15, 18), True),  # a piece from inside the unit
        ((20, 60), True),  # half of the unit
        ((21, 60), False),  # just under half
        ((29, 100), False),  # touches a single line
        ((30, 60), False),  # the next lines
    ],
)
def test_a_chunk_covers_a_unit_when_half_of_the_smaller_one_overlaps(
    lines: tuple[int, int], expected: bool
) -> None:
    assert covers(chunk(*lines), target(10, 29)) is expected


def test_the_same_lines_of_another_file_do_not_count() -> None:
    assert not covers(chunk(10, 29, path="b.asp"), target(10, 29))


def test_a_file_summary_only_covers_the_file_itself() -> None:
    summary = chunk(1, 100, kind="file_summary", name="a.asp")

    assert not covers(summary, target(10, 29))
    assert covers(summary, target(1, 100, name="a.asp"))


def test_first_hits_gives_the_rank_of_each_target() -> None:
    chunks = [chunk(200, 220), chunk(1, 50), chunk(10, 29)]
    targets = [target(10, 29), target(200, 220), target(500, 510)]

    assert first_hits(chunks, targets) == [2, 1, None]


def test_scores_when_one_of_two_units_is_found_third() -> None:
    scores = score_question([3, None])

    assert scores.recall_at_5 == 0.5
    assert scores.recall_at_10 == 0.5
    assert scores.mrr == pytest.approx(1 / 3)
    assert scores.ndcg_at_10 == pytest.approx((1 / log2(4)) / (1 + 1 / log2(3)))


def test_recall_depends_on_the_cutoff() -> None:
    scores = score_question([6])

    assert (scores.recall_at_5, scores.recall_at_10) == (0.0, 1.0)


def test_a_perfect_ranking_scores_one() -> None:
    assert score_question([1, 2]).ndcg_at_10 == pytest.approx(1.0)


def test_one_chunk_covering_two_units_is_capped_at_one() -> None:
    assert score_question([1, 1]).ndcg_at_10 == 1.0


def test_nothing_found_scores_zero() -> None:
    scores = score_question([None])

    assert (scores.recall_at_10, scores.mrr, scores.ndcg_at_10) == (0.0, 0.0, 0.0)
    assert (scores.hit_rate_at_5, scores.recall_at_5_norm) == (0.0, 0.0)


@pytest.mark.parametrize(
    ("hits", "expected"),
    [([5, None, None], 1.0), ([6, 7], 0.0), ([None], 0.0)],
)
def test_one_unit_in_the_top_5_is_a_hit(hits: list[int | None], expected: float) -> None:
    assert score_question(hits).hit_rate_at_5 == expected


@pytest.mark.parametrize("hits", [[3, None], [1, 2, 6, None, 4], [None, None]])
def test_normalized_recall_equals_recall_with_up_to_5_relevant_units(
    hits: list[int | None],
) -> None:
    scores = score_question(hits)

    assert scores.recall_at_5_norm == scores.recall_at_5


def test_normalized_recall_divides_by_5_when_there_are_more_relevant_units() -> None:
    # 11 relevant units: plain recall can reach at most 5/11; the normalized one reaches 1.
    full = score_question([1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11])
    partial = score_question([1, 3, None, None, None, None, None, None, None, None, None])

    assert full.recall_at_5 == pytest.approx(5 / 11)
    assert full.recall_at_5_norm == 1.0
    assert partial.recall_at_5_norm == pytest.approx(2 / 5)
