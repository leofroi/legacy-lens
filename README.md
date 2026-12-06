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

## Quick start

<!-- TODO (stage 0) -->

```bash
cp .env.example .env   # add your API keys
docker compose up -d
python -m legacylens.ingest ./sample-repo
```

## Design decisions

<!-- TODO: link to docs/DESIGN.md and summarize key trade-offs (custom parser, no LangChain, RRF, etc.) -->

## Sample codebase

<!-- TODO: name, link and license of the open-source repo used -->

## Limitations

<!-- TODO: heuristic call resolution, generated code is not executed, etc. -->

## License

MIT
