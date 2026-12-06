"""Question answering v0 (baseline): embed the question, vector top-k, one LLM call.

Every question is logged in query_logs with what was retrieved, timings, tokens and cost.
"""

import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from legacylens.db.models import QueryLog, Repository
from legacylens.generation.prompt import (
    REFUSAL_ANSWER,
    SYSTEM_PROMPT,
    Citation,
    build_prompt,
    extract_citations,
)
from legacylens.providers.base import Embedder, LLMClient, Pricing
from legacylens.retrieval.vector import Chunk, Strategy, vector_search


class RepositoryNotFoundError(LookupError):
    pass


@dataclass
class AskResult:
    answer: str
    citations: list[Citation]
    chunks: list[Chunk]
    timings_ms: dict[str, float]
    embedding_tokens: int
    input_tokens: int
    output_tokens: int
    cost_usd: float
    stop_reason: str | None
    log_id: int
    config: dict[str, object] = field(default_factory=dict)


def ask(
    session: Session,
    repo_name: str,
    question: str,
    strategy: Strategy,
    k: int,
    embedder: Embedder,
    llm: LLMClient,
    embedding_pricing: Pricing,
    llm_pricing: Pricing,
) -> AskResult:
    started = time.perf_counter()
    timings: dict[str, float] = {}

    repo_id = session.scalar(select(Repository.id).where(Repository.name == repo_name))
    if repo_id is None:
        raise RepositoryNotFoundError(repo_name)

    with _timer(timings, "embed_query"):
        query = embedder.embed([question], "query")
    with _timer(timings, "retrieve"):
        chunks = vector_search(session, repo_id, query.vectors[0], strategy, k)
    with _timer(timings, "generate"):
        completion = llm.complete(SYSTEM_PROMPT, build_prompt(question, chunks))
    timings["total"] = _ms_since(started)

    answer = REFUSAL_ANSWER if completion.stop_reason == "refusal" else completion.text
    cost = embedding_pricing.cost(query.tokens) + llm_pricing.cost(
        completion.input_tokens, completion.output_tokens
    )
    config: dict[str, object] = {
        "repo": repo_name,
        "strategy": strategy,
        "k": k,
        "embedding_model": embedder.model,
        "llm_model": llm.model,
        "embedding_tokens": query.tokens,
        "stop_reason": completion.stop_reason,
    }
    log = QueryLog(
        question=question,
        config=config,
        retrieved=[{"source": c.source, "id": c.id, "score": round(c.score, 4)} for c in chunks],
        answer=answer,
        timings_ms=timings,
        tokens_in=completion.input_tokens,
        tokens_out=completion.output_tokens,
        cost_usd=Decimal(f"{cost:.6f}"),
    )
    session.add(log)
    session.flush()

    return AskResult(
        answer=answer,
        citations=extract_citations(answer, chunks),
        chunks=chunks,
        timings_ms=timings,
        embedding_tokens=query.tokens,
        input_tokens=completion.input_tokens,
        output_tokens=completion.output_tokens,
        cost_usd=cost,
        stop_reason=completion.stop_reason,
        log_id=log.id,
        config=config,
    )


@contextmanager
def _timer(timings: dict[str, float], name: str) -> Iterator[None]:
    started = time.perf_counter()
    yield
    timings[name] = _ms_since(started)


def _ms_since(started: float) -> float:
    return round((time.perf_counter() - started) * 1000, 1)
