"""Retrieval evaluation end to end, with a fake embedder and the test database."""

import json
import shutil
from datetime import date
from pathlib import Path

import pytest
from sqlalchemy.orm import Session

from fakes import FakeEmbedder
from legacylens.eval.golden import GoldenQuestion
from legacylens.eval.run import evaluate_retrieval, markdown_table, write_result
from legacylens.ingest.embedding import embed_queries, embed_repository
from legacylens.ingest.pipeline import ingest_repository

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"

QUESTIONS = [
    GoldenQuestion(
        id="locate-01",
        repo="shop",
        category="locate",
        question="SaveOrder total",
        relevant=["inc_db.asp#SaveOrder"],
        reference_answer="In SaveOrder.",
    ),
    GoldenQuestion(
        id="explain-01",
        repo="shop",
        category="explain",
        question="What does SaveOrder do?",
        relevant=["inc_db.asp#SaveOrder"],
        reference_answer="It stores an order.",
    ),
]


@pytest.fixture
def shop(db_session: Session, tmp_path: Path) -> Session:
    shutil.copytree(FIXTURES / "asp", tmp_path / "shop")
    ingest_repository(db_session, tmp_path / "shop")
    embed_repository(db_session, "shop", FakeEmbedder())
    return db_session


@pytest.mark.parametrize(("config", "source"), [("A", "window"), ("B", "unit")])
def test_each_config_searches_its_own_chunks(shop: Session, config: str, source: str) -> None:
    result = evaluate_retrieval(shop, config, QUESTIONS, FakeEmbedder())

    assert result["config"]["name"] == config
    assert result["config"]["embedding_model"] == "fake-embedder"
    first = result["questions"][0]
    assert {c["source"] for c in first["retrieved"]} == {source}
    assert len(first["retrieved"]) <= 10
    assert first["hits"]["inc_db.asp#SaveOrder"] is not None
    assert first["scores"]["recall_at_10"] == 1.0
    assert result["metrics"]["overall"]["questions"] == 2
    assert set(result["metrics"]["by_category"]) == {"locate", "explain"}


def test_question_vectors_are_cached_apart_from_documents(shop: Session) -> None:
    embedder = FakeEmbedder()

    first = embed_queries(shop, embedder, ["one", "two", "one"])
    again = embed_queries(shop, embedder, ["two", "one"])

    assert embedder.calls == [["one", "two"]]
    assert first[0] == first[2]
    assert again[0] == pytest.approx(first[1], abs=1e-6)


def test_result_file_and_table(shop: Session, tmp_path: Path) -> None:
    results = [evaluate_retrieval(shop, name, QUESTIONS, FakeEmbedder()) for name in ("A", "B")]

    path = write_result(results[0], tmp_path / "results", date(2026, 12, 14))
    table = markdown_table(results)

    assert path.name == "2026-12-14_A.json"
    assert json.loads(path.read_text(encoding="utf-8")) == results[0]
    lines = table.splitlines()
    assert lines[0] == (
        "| Config | Questions | n | Recall@5 | Recall@5 norm | Hit rate@5 | Recall@10 | MRR"
        " | nDCG@10 |"
    )
    assert lines[1] == "|---|---|---|---|---|---|---|---|---|"
    assert all(line.count("|") == 10 for line in lines[2:])
    assert [line.split(" | ")[:2] for line in lines[2:]] == [
        ["| A", "all"],
        ["| A", "locate"],
        ["| A", "explain"],
        ["| B", "all"],
        ["| B", "locate"],
        ["| B", "explain"],
    ]
