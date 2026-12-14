# LegacyLens

> RAG assistant that helps you understand and modernize Classic ASP and VB6 codebases, with every answer linked to the exact file and lines.

<!-- TODO (stage 9): 1–2 minute demo GIF or video here -->

## Why

Many companies still run critical systems on Classic ASP and VB6. The people who wrote them are gone, there is no documentation, and nobody wants to touch them. Before you can migrate, you need to understand them.

LegacyLens answers questions like:

- "Where is the wholesale discount calculated?"
- "Which pages write to the `Orders` table?"
- "What breaks if I change `ValidateUser`?"

It also proposes a Python/FastAPI version of a function, with its assumptions and risks.

## Highlights

- **Code-aware chunking**: splits by `Sub` / `Function` / ASP blocks, not by character count.
- **Dependency graph**: includes, calls, and SQL tables read or written.
- **Hybrid search**: pgvector + PostgreSQL full-text + trigram search, fused with RRF, then reranked.
- **Verified citations**: every citation is checked against the retrieved code.
- **Measured, not guessed**: a hand-written evaluation set and a comparison of retrieval strategies (see below).
- **Cost and latency per query**, logged by stage.
- **Secret masking** before any code is sent to an LLM.

## Architecture

<!-- TODO: Mermaid diagram -->

## Evaluation results

<!-- TODO (stages 3–6): results table A–F -->

| Config | Chunking | Retrieval | Recall@5 | MRR | Faithfulness | p50 latency | Cost/query |
|---|---|---|---|---|---|---|---|
| A | Fixed windows | Vector | – | – | – | – | – |
| B | Code units | Vector | – | – | – | – | – |
| C | Code units | Hybrid (RRF) | – | – | – | – | – |
| D | Code units | Hybrid + rerank | – | – | – | – | – |
| E | Units + context summary | Hybrid + rerank | – | – | – | – | – |
| F | Units + context summary | Hybrid + rerank + graph | – | – | – | – | – |

<!-- TODO (stage 3): fill in the judge-human agreement -->

Planned: faithfulness scored by an LLM judge (Gemini) and checked against human labels.
Judge-human agreement: pending (n = 30 hand-labeled answers).

## Quick start



Answers come from a local model by default (free). Install [Ollama](https://ollama.com), then
`ollama pull qwen2.5-coder:7b` and set `OLLAMA_CONTEXT_LENGTH=8192` before starting it, so long
prompts are not truncated. To use Claude instead, set `LEGACYLENS_LLM_PROVIDER=anthropic`.

```bash
cp .env.example .env   # add your Voyage key
docker compose up -d   # PostgreSQL 16 + pgvector on localhost:5433
uv sync
uv run alembic upgrade head
uv run python scripts/fetch_sample_repos.py
uv run uvicorn legacylens.api.app:app --reload   # GET /health
uv run python -m legacylens.ingest ./sample-repos/snitz-forums   # stage 1
```

## Design decisions

<!-- TODO: link to docs/DESIGN.md and summarize key trade-offs (custom parser, no LangChain, RRF, etc.) -->

## Sample codebase

LegacyLens is developed and evaluated against two open-source codebases. They are not vendored in this repo: `scripts/fetch_sample_repos.py` clones them into `sample-repos/` at a pinned commit.

| Codebase | Language | License |
|---|---|---|
| [Snitz Forums 2000 (speedball-pro)](https://github.com/gavincox/snitz-speedball-pro) | Classic ASP / VBScript | GPL-2.0 |
| [vb6-inventory-parfum](https://github.com/xxdoc/vb6-inventory-parfum) | Visual Basic 6 + MySQL | GPL-2.0 |

## Limitations

<!-- TODO: heuristic call resolution, generated code is not executed, etc. -->

## License

MIT
