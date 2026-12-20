"""Generated answers are saved one by one, with everything needed to judge them later."""

import hashlib
import json
import shutil
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from fakes import FakeEmbedder, FakeLLM
from legacylens.db.models import QueryLog
from legacylens.eval.answers import (
    AnswersError,
    answer_questions,
    answer_table,
    summarize_answers,
    verify_saved_answers,
)
from legacylens.eval.golden import Category, GoldenQuestion
from legacylens.ingest.embedding import embed_repository
from legacylens.ingest.pipeline import ingest_repository
from legacylens.providers.base import Completion, ProviderError

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
DAY = date(2026, 12, 19)


def question(id_: str, text: str, category: Category = "locate") -> GoldenQuestion:
    return GoldenQuestion(
        id=id_,
        repo="shop",
        category=category,
        question=text,
        relevant=["inc_db.asp#SaveOrder"],
        reference_answer="In SaveOrder.",
    )


QUESTIONS = [
    question("locate-01", "SaveOrder total"),
    question("locate-02", "Where is FormatMoney?"),
    question("explain-01", "What does SaveOrder do?", "explain"),
]


class FailingLLM(FakeLLM):
    """Answers `good` questions and then fails, like a server that goes down."""

    def __init__(self, good: int) -> None:
        super().__init__()
        self.good = good

    def complete(self, system: str, prompt: str) -> Completion:
        if len(self.prompts) == self.good:
            raise ProviderError("local LLM timed out")
        return super().complete(system, prompt)


@pytest.fixture
def shop(db_session: Session, tmp_path: Path) -> Session:
    shutil.copytree(FIXTURES / "asp", tmp_path / "shop")
    ingest_repository(db_session, tmp_path / "shop")
    embed_repository(db_session, "shop", FakeEmbedder())
    return db_session


def run(
    session: Session, folder: Path, llm: FakeLLM, commit: str = "abc123", day: date = DAY
) -> Path:
    return answer_questions(
        session, "B", QUESTIONS, FakeEmbedder(), llm, k=3, folder=folder, day=day, commit=commit
    )


def test_file_has_what_the_judge_needs(shop: Session, tmp_path: Path) -> None:
    llm = FakeLLM()

    path = run(shop, tmp_path / "answers", llm)

    assert path.name == "2026-12-19_B.json"
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["config"] == {
        "name": "B",
        "strategy": "units",
        "k": 3,
        "llm_model": "fake-llm",
        "llm_context_tokens": 100_000,
        "llm_max_output_tokens": 1024,
        "embedding_model": "fake-embedder",
        "code_commit": "abc123",
    }
    assert saved["date"] == "2026-12-19"
    assert [a["id"] for a in saved["answers"]] == ["locate-01", "locate-02", "explain-01"]
    first = saved["answers"][0]
    assert first["question"] == "SaveOrder total"
    assert first["category"] == "locate"
    assert first["repo"] == "shop"
    assert first["answer"].startswith("Fake answer")
    assert first["citations"][0]["status"] == "verified"
    assert first["stop_reason"] == "end_turn"
    assert first["tokens"]["input"] > 0
    assert set(first["timings_ms"]) == {"retrieve", "generate", "total"}


def test_fragments_are_saved_by_location_and_hash_without_their_code(
    shop: Session, tmp_path: Path
) -> None:
    llm = FakeLLM()

    path = run(shop, tmp_path / "answers", llm)

    chunk = json.loads(path.read_text(encoding="utf-8"))["answers"][0]["chunks"][0]
    assert set(chunk) == {"source", "path", "start_line", "end_line", "kind", "name", "sha256"}
    _, prompt = llm.prompts[0]
    sent = prompt.split("```vb\n", 1)[1].split("\n```", 1)[0]
    assert chunk["sha256"] == hashlib.sha256(sent.encode("utf-8")).hexdigest()


def test_interrupted_run_resumes_where_it_stopped(shop: Session, tmp_path: Path) -> None:
    folder = tmp_path / "answers"
    with pytest.raises(ProviderError):
        run(shop, folder, FailingLLM(good=2))
    partial = json.loads((folder / "2026-12-19_B.json").read_text(encoding="utf-8"))
    assert [a["id"] for a in partial["answers"]] == ["locate-01", "locate-02"]

    llm = FakeLLM()
    path = run(shop, folder, llm, day=date(2026, 12, 20))  # the next day: same file

    assert path.name == "2026-12-19_B.json"
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert len(llm.prompts) == 1
    assert saved["answers"][:2] == partial["answers"]
    assert len(saved["answers"]) == 3


def test_finished_answers_are_never_generated_again(shop: Session, tmp_path: Path) -> None:
    path = run(shop, tmp_path / "answers", FakeLLM())
    before = path.read_bytes()
    llm = FakeLLM()

    again = run(shop, tmp_path / "answers", llm, commit="def456", day=date(2026, 12, 25))

    assert again == path
    assert llm.prompts == []
    assert path.read_bytes() == before


def test_a_partial_file_is_not_mixed_with_other_settings(shop: Session, tmp_path: Path) -> None:
    folder = tmp_path / "answers"
    with pytest.raises(ProviderError):
        run(shop, folder, FailingLLM(good=1))

    with pytest.raises(AnswersError, match="code_commit"):
        run(shop, folder, FakeLLM(), commit="def456")


def test_answers_do_not_go_to_the_query_log(shop: Session, tmp_path: Path) -> None:
    run(shop, tmp_path / "answers", FakeLLM())

    assert shop.scalar(select(func.count()).select_from(QueryLog)) == 0


def test_saved_citations_are_checked_again_without_touching_the_rest(
    shop: Session, tmp_path: Path
) -> None:
    path = run(shop, tmp_path / "answers", FakeLLM())
    saved = json.loads(path.read_text(encoding="utf-8"))
    for answer in saved["answers"]:  # as an older verifier would have left them
        answer["answer"] = "It is in SaveOrder [2]."
        answer["citations"] = []
    path.write_text(json.dumps(saved), encoding="utf-8")

    verify_saved_answers(shop, path, commit="def456")

    after = json.loads(path.read_text(encoding="utf-8"))
    for answer in after["answers"]:
        (citation,) = answer["citations"]
        second = answer["chunks"][1]
        assert citation["cited_by"] == "fragment_number"
        assert citation["status"] == "verified"
        assert (citation["path"], citation["start_line"]) == (second["path"], second["start_line"])
        answer["citations"] = []
    # The answers still name the code that wrote them; the new check names its own.
    assert after.pop("citations_commit") == "def456"
    assert after == saved


def test_saved_answers_of_a_missing_repository_are_not_changed(
    shop: Session, tmp_path: Path
) -> None:
    path = run(shop, tmp_path / "answers", FakeLLM())
    saved = json.loads(path.read_text(encoding="utf-8"))
    saved["answers"][1]["repo"] = "gone"
    path.write_text(json.dumps(saved), encoding="utf-8")
    before = path.read_bytes()

    with pytest.raises(AnswersError, match="gone"):
        verify_saved_answers(shop, path, commit="def456")

    assert path.read_bytes() == before


def saved_answer(
    category: str, total_ms: float, *statuses: str, cited_by: str = "path"
) -> dict[str, Any]:
    return {
        "category": category,
        "citations": [
            {"status": s, "normalized": s == "verified", "cited_by": cited_by} for s in statuses
        ],
        "timings_ms": {"total": total_ms},
    }


def test_summary_counts_citations_and_answers_without_them() -> None:
    answers = [
        saved_answer("locate", 1000, "verified", "verified", "invalid"),
        saved_answer("locate", 3000),
        saved_answer("impact", 2000, "not_in_context"),
    ]

    summary = summarize_answers(answers)

    assert summary["overall"] == {
        "answers": 3,
        "cited_in_format": 0.6667,
        "cited_by_number_only": 0.0,
        "without_citations": 0.3333,
        "citations": 4,
        "verified": 0.5,
        "not_in_context": 0.25,
        "invalid": 0.25,
        "normalized": 0.5,
        "latency_p50_ms": 2000,
        "latency_p95_ms": 3000,
    }
    assert list(summary["by_category"]) == ["locate", "impact"]
    assert summary["by_category"]["locate"]["without_citations"] == 0.5


def test_each_answer_counts_once_by_how_it_cites() -> None:
    by_number = saved_answer("locate", 1000, "verified", cited_by="fragment_number")
    mixed = saved_answer("locate", 1000, "verified")
    mixed["citations"] += by_number["citations"]
    answers = [
        mixed,  # it did use the requested format
        saved_answer("locate", 1000, "verified", "invalid", cited_by="fragment_number"),
        by_number,
        saved_answer("locate", 1000),
    ]

    overall = summarize_answers(answers)["overall"]

    assert overall["cited_in_format"] == 0.25
    assert overall["cited_by_number_only"] == 0.5
    assert overall["without_citations"] == 0.25


def test_shares_are_empty_when_nothing_is_cited() -> None:
    summary = summarize_answers([saved_answer("locate", 1000)])

    assert summary["overall"]["citations"] == 0
    assert summary["overall"]["verified"] is None
    table = answer_table("B", summary)
    assert table.splitlines()[2] == "| B | all | 1 | 0% | 0% | 100% | 0 | – | – | – | 1 s | 1 s |"
