"""Question answering v0 (baseline): embed the question, vector top-k, one LLM call.

Every question is logged in query_logs with what was retrieved, timings, tokens and cost.
"""

import time
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from legacylens.db.models import QueryLog, Repository
from legacylens.generation.citations import Citation, indexed_last_lines, verify_citations
from legacylens.generation.prompt import (
    REFUSAL_ANSWER,
    SYSTEM_PROMPT,
    build_prompt,
    fit_to_budget,
)
from legacylens.providers.base import Completion, Embedder, LLMClient, Pricing
from legacylens.retrieval.vector import Chunk, Strategy, vector_search


class RepositoryNotFoundError(LookupError):
    pass


@dataclass
class AskResult:
    answer: str
    citations: list[Citation]
    chunks: list[Chunk]
    """The fragments sent to the model, in rank order."""
    chunks_dropped: int
    """Retrieved fragments left out because the prompt budget was full."""
    timings_ms: dict[str, float]
    embedding_tokens: int
    input_tokens: int
    output_tokens: int
    cost_usd: float
    stop_reason: str | None
    log_id: int
    config: dict[str, object] = field(default_factory=dict)


@dataclass
class Generated:
    """One answer, from retrieval to verified citations. Shared by /ask and the evaluation."""

    answer: str
    citations: list[Citation]
    retrieved: list[Chunk]
    chunks: list[Chunk]
    """The retrieved fragments that fit the prompt budget, sent to the model in rank order."""
    completion: Completion
    timings_ms: dict[str, float]


def generate(
    session: Session,
    repo_id: int,
    question: str,
    query_vector: Sequence[float],
    strategy: Strategy,
    k: int,
    llm: LLMClient,
) -> Generated:
    timings: dict[str, float] = {}
    with _timer(timings, "retrieve"):
        retrieved = vector_search(session, repo_id, query_vector, strategy, k)
    chunks = fit_to_budget(question, retrieved, prompt_budget(llm))
    with _timer(timings, "generate"):
        completion = llm.complete(SYSTEM_PROMPT, build_prompt(question, chunks))
    answer = REFUSAL_ANSWER if completion.stop_reason == "refusal" else completion.text
    citations = verify_citations(answer, chunks, indexed_last_lines(session, repo_id))
    return Generated(answer, citations, retrieved, chunks, completion, timings)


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
    generated = generate(session, repo_id, question, query.vectors[0], strategy, k, llm)
    timings |= generated.timings_ms
    timings["total"] = _ms_since(started)

    answer, chunks, retrieved = generated.answer, generated.chunks, generated.retrieved
    completion = generated.completion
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
        "prompt_budget_tokens": prompt_budget(llm),
        "chunks_dropped": len(retrieved) - len(chunks),
    }
    log = QueryLog(
        question=question,
        config=config,
        retrieved=[
            {
                "source": c.source,
                "id": c.id,
                "score": round(c.score, 4),
                "in_prompt": rank < len(chunks),
            }
            for rank, c in enumerate(retrieved)
        ],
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
        citations=generated.citations,
        chunks=chunks,
        chunks_dropped=len(retrieved) - len(chunks),
        timings_ms=timings,
        embedding_tokens=query.tokens,
        input_tokens=completion.input_tokens,
        output_tokens=completion.output_tokens,
        cost_usd=cost,
        stop_reason=completion.stop_reason,
        log_id=log.id,
        config=config,
    )


BUDGET_SAFETY = 0.9
"""Share of the room left by the answer that the prompt may use: token counts are estimates."""


def prompt_budget(llm: LLMClient) -> int:
    """Estimated tokens the prompt (system included) may take, leaving room for the answer."""
    return int((llm.context_tokens - llm.max_output_tokens) * BUDGET_SAFETY)


@contextmanager
def _timer(timings: dict[str, float], name: str) -> Iterator[None]:
    started = time.perf_counter()
    yield
    timings[name] = _ms_since(started)


def _ms_since(started: float) -> float:
    return round((time.perf_counter() - started) * 1000, 1)
