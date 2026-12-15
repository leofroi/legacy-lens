"""Run the golden questions through one retrieval configuration (DESIGN.md §8.3)."""

import json
import time
from collections.abc import Sequence
from dataclasses import asdict
from datetime import date
from pathlib import Path
from typing import Any, get_args

from sqlalchemy import select
from sqlalchemy.orm import Session

from legacylens.db.models import Repository
from legacylens.eval.golden import Category, GoldenQuestion, resolve_targets
from legacylens.eval.metrics import MIN_OVERLAP, Scores, first_hits, mean_scores, score_question
from legacylens.ingest.embedding import embed_queries
from legacylens.providers.base import Embedder
from legacylens.retrieval.vector import Strategy, vector_search

CONFIGS: dict[str, Strategy] = {"A": "windows", "B": "units"}
"""Configurations available so far. C to F come with stages 4 to 6."""

TOP_K = 10


def evaluate_retrieval(
    session: Session, config: str, questions: Sequence[GoldenQuestion], embedder: Embedder
) -> dict[str, Any]:
    strategy = CONFIGS[config]
    targets = resolve_targets(session, questions)
    repo_ids = {name: id_ for id_, name in session.execute(select(Repository.id, Repository.name))}
    vectors = embed_queries(session, embedder, [q.question for q in questions])

    details: list[dict[str, Any]] = []
    scored: list[tuple[Category, Scores]] = []
    for question, vector in zip(questions, vectors, strict=True):
        started = time.perf_counter()
        chunks = vector_search(session, repo_ids[question.repo], vector, strategy, TOP_K)
        elapsed_ms = (time.perf_counter() - started) * 1000
        hits = first_hits(chunks, targets[question.id])
        scores = score_question(hits)
        scored.append((question.category, scores))
        details.append(
            {
                "id": question.id,
                "category": question.category,
                "hits": {
                    t.unit_id: rank for t, rank in zip(targets[question.id], hits, strict=True)
                },
                "scores": asdict(scores),
                "retrieve_ms": round(elapsed_ms, 1),
                "retrieved": [
                    {
                        "source": c.source,
                        "location": c.location,
                        "name": c.name,
                        "score": round(c.score, 4),
                    }
                    for c in chunks
                ],
            }
        )

    by_category = {
        category: _summary([s for c, s in scored if c == category])
        for category in get_args(Category)
        if any(c == category for c, _ in scored)
    }
    return {
        "config": {
            "name": config,
            "strategy": strategy,
            "embedding_model": embedder.model,
            "top_k": TOP_K,
            "min_overlap": MIN_OVERLAP,
        },
        "metrics": {"overall": _summary([s for _, s in scored]), "by_category": by_category},
        "questions": details,
    }


def write_result(result: dict[str, Any], folder: Path, day: date) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{day.isoformat()}_{result['config']['name']}.json"
    text = json.dumps(result, indent=2, ensure_ascii=False) + "\n"
    path.write_text(text, encoding="utf-8", newline="\n")
    return path


TABLE_COLUMNS = {
    "recall_at_5": "Recall@5",
    "recall_at_5_norm": "Recall@5 norm",
    "hit_rate_at_5": "Hit rate@5",
    "recall_at_10": "Recall@10",
    "mrr": "MRR",
    "ndcg_at_10": "nDCG@10",
}


def markdown_table(results: Sequence[dict[str, Any]]) -> str:
    header = ["Config", "Questions", "n", *TABLE_COLUMNS.values()]
    lines = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    for result in results:
        metrics = result["metrics"]
        for label, row in [("all", metrics["overall"]), *metrics["by_category"].items()]:
            values = [row[key] for key in TABLE_COLUMNS]
            cells = " | ".join(f"{value:.2f}" for value in values)
            lines.append(f"| {result['config']['name']} | {label} | {row['questions']} | {cells} |")
    return "\n".join(lines)


def _summary(scores: Sequence[Scores]) -> dict[str, float]:
    means = {key: round(value, 4) for key, value in asdict(mean_scores(scores)).items()}
    return {"questions": len(scores), **means}
