"""Generate the answers to the golden questions and keep them in a file (DESIGN.md §8.4).

The LLM judge and the human labels score the saved answers, so both see the same text and
nothing is generated twice. Fragments are saved by location and hash, not by content: the
code belongs to the sample repositories and is read back from the index.
"""

import hashlib
import json
import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import date
from pathlib import Path
from typing import Any, get_args

from sqlalchemy import select
from sqlalchemy.orm import Session

from legacylens.db.models import Repository
from legacylens.eval.golden import Category, GoldenQuestion, resolve_targets
from legacylens.eval.run import CONFIGS
from legacylens.generation.ask import Generated, generate
from legacylens.generation.citations import indexed_last_lines, verify_citations
from legacylens.ingest.embedding import embed_queries
from legacylens.providers.base import Embedder, LLMClient


class AnswersError(ValueError):
    """The saved answers cannot be continued, or checked again, as things are now."""


@dataclass(frozen=True)
class SavedFragment:
    """A fragment as the file keeps it: where it is, without its code."""

    path: str
    start_line: int
    end_line: int
    kind: str


def answer_questions(
    session: Session,
    config: str,
    questions: Sequence[GoldenQuestion],
    embedder: Embedder,
    llm: LLMClient,
    *,
    k: int,
    folder: Path,
    day: date,
    commit: str,
    report: Callable[[str], None] = lambda line: None,
) -> Path:
    """Answer the questions that the newest file of `config` does not have yet, saving after
    each one. A finished file is returned as it is: answers are never generated again."""
    header = {
        "name": config,
        "strategy": CONFIGS[config],
        "k": k,
        "llm_model": llm.model,
        "llm_context_tokens": llm.context_tokens,
        "llm_max_output_tokens": llm.max_output_tokens,
        "embedding_model": embedder.model,
        "code_commit": commit,
    }
    existing = sorted(folder.glob(f"????-??-??_{config}.json"))
    if existing:
        path = existing[-1]
        saved = load_answers(path)
    else:
        path = folder / f"{day.isoformat()}_{config}.json"
        saved = {"date": day.isoformat(), "config": header, "answers": []}

    done = {a["id"] for a in saved["answers"]}
    pending = [q for q in questions if q.id not in done]
    if not pending:
        report(f"{path} is already complete: nothing to generate.")
        return path
    changed = [key for key, value in header.items() if saved["config"].get(key) != value]
    if changed:
        raise AnswersError(
            f"{path} was started with other settings ({', '.join(changed)}): "
            "finish it with those, or use another --output"
        )

    resolve_targets(session, questions)  # fails now, not hours later, if a repo is missing
    repo_ids = {name: id_ for id_, name in session.execute(select(Repository.id, Repository.name))}
    vectors = embed_queries(session, embedder, [q.question for q in pending])
    for question, vector in zip(pending, vectors, strict=True):
        result = generate(
            session, repo_ids[question.repo], question.question, vector, CONFIGS[config], k, llm
        )
        saved["answers"].append(_to_json(question, result))
        _write(path, saved)
        seconds = saved["answers"][-1]["timings_ms"]["total"] / 1000
        report(f"[{len(saved['answers'])}/{len(questions)}] {question.id} ({seconds:.0f} s)")
    return path


def verify_saved_answers(session: Session, path: Path, *, commit: str) -> None:
    """Check the citations of the saved answers again with the current code. Nothing is
    generated: only `citations` changes, plus `citations_commit`, the code that checked them."""
    saved = load_answers(path)
    repo_ids = {name: id_ for id_, name in session.execute(select(Repository.id, Repository.name))}
    missing = sorted({a["repo"] for a in saved["answers"]} - repo_ids.keys())
    if missing:
        raise AnswersError(f"not indexed: {', '.join(missing)}")
    last_lines = {
        repo: indexed_last_lines(session, repo_ids[repo])
        for repo in {a["repo"] for a in saved["answers"]}
    }
    for answer in saved["answers"]:
        fragments = [
            SavedFragment(c["path"], c["start_line"], c["end_line"], c["kind"])
            for c in answer["chunks"]
        ]
        citations = verify_citations(answer["answer"], fragments, last_lines[answer["repo"]])
        answer["citations"] = [asdict(c) for c in citations]
    answers = saved.pop("answers")
    _write(path, {**saved, "citations_commit": commit, "answers": answers})


def load_answers(path: Path) -> dict[str, Any]:
    data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return data


def summarize_answers(answers: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Citation and latency metrics, overall and by category."""
    return {
        "overall": _summary(answers),
        "by_category": {
            category: _summary([a for a in answers if a["category"] == category])
            for category in get_args(Category)
            if any(a["category"] == category for a in answers)
        },
    }


def answer_table(config: str, summary: Mapping[str, Any]) -> str:
    header = [
        "Config",
        "Questions",
        "n",
        "Cites as asked",
        "Only by number",
        "No citations",
        "Citations",
        "Verified",
        "Not in context",
        "Invalid",
        "p50",
        "p95",
    ]
    lines = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    for label, row in [("all", summary["overall"]), *summary["by_category"].items()]:
        cells = [
            config,
            label,
            str(row["answers"]),
            _percent(row["cited_in_format"]),
            _percent(row["cited_by_number_only"]),
            _percent(row["without_citations"]),
            str(row["citations"]),
            *(_percent(row[status]) for status in ("verified", "not_in_context", "invalid")),
            *(f"{row[key] / 1000:.0f} s" for key in ("latency_p50_ms", "latency_p95_ms")),
        ]
        lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines)


def _to_json(question: GoldenQuestion, result: Generated) -> dict[str, Any]:
    return {
        "id": question.id,
        "repo": question.repo,
        "category": question.category,
        "question": question.question,
        "answer": result.answer,
        "citations": [asdict(c) for c in result.citations],
        "chunks": [
            {
                "source": c.source,
                "path": c.path,
                "start_line": c.start_line,
                "end_line": c.end_line,
                "kind": c.kind,
                "name": c.name,
                "sha256": hashlib.sha256(c.content.encode("utf-8")).hexdigest(),
            }
            for c in result.chunks
        ],
        "chunks_dropped": len(result.retrieved) - len(result.chunks),
        "timings_ms": {
            **result.timings_ms,
            "total": round(sum(result.timings_ms.values()), 1),
        },
        "tokens": {
            "input": result.completion.input_tokens,
            "output": result.completion.output_tokens,
        },
        "stop_reason": result.completion.stop_reason,
    }


def _write(path: Path, data: Mapping[str, Any]) -> None:
    """Replace the file in one step, so an interruption never leaves half a file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_suffix(".tmp")
    text = json.dumps(data, indent=2, ensure_ascii=False) + "\n"
    partial.write_text(text, encoding="utf-8", newline="\n")
    partial.replace(path)


def _summary(answers: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    citations = [c for a in answers for c in a["citations"]]
    styles = [{c["cited_by"] for c in a["citations"]} for a in answers]
    latencies = sorted(a["timings_ms"]["total"] for a in answers)

    def share(count: int, total: int) -> float | None:
        return round(count / total, 4) if total else None

    return {
        "answers": len(answers),
        # How each answer cites: these three add up to 1.
        "cited_in_format": share(sum("path" in s for s in styles), len(answers)),
        "cited_by_number_only": share(sum(s == {"fragment_number"} for s in styles), len(answers)),
        "without_citations": share(sum(not s for s in styles), len(answers)),
        # How good the citations are, whatever their format.
        "citations": len(citations),
        **{
            status: share(sum(c["status"] == status for c in citations), len(citations))
            for status in ("verified", "not_in_context", "invalid")
        },
        "normalized": share(sum(c["normalized"] for c in citations), len(citations)),
        "latency_p50_ms": _percentile(latencies, 0.50),
        "latency_p95_ms": _percentile(latencies, 0.95),
    }


def _percentile(ordered: Sequence[float], share: float) -> float:
    """Nearest-rank percentile: always one of the measured values."""
    return ordered[math.ceil(share * len(ordered)) - 1]


def _percent(value: float | None) -> str:
    return "–" if value is None else f"{value:.0%}"
