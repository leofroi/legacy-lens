# CLAUDE.md — LegacyLens

LegacyLens is a RAG assistant for understanding and modernizing Classic ASP (VBScript) and VB6 codebases.

Read before working:
- `docs/DESIGN.md`: architecture, data model, retrieval and evaluation.
- `docs/PLAN.md`: stages, current status and definition of done.

## Workflow
- Propose a short plan before writing code for a stage or task.
- Work in small, reviewable steps: one logical change per commit.
- After each step, summarize what changed and why.
- Do not add dependencies without stating what they are for and which alternative was discarded.
- If a change contradicts `docs/DESIGN.md`, flag it and update the document in the same commit.

## Code conventions
- Code, comments, identifiers, commit messages and README in English.
- Python 3.14 with full type hints, Pydantic v2, SQLAlchemy 2.0 (`select()` style), psycopg 3.
- Layout: `src/legacylens/` with `parsing/`, `ingest/`, `retrieval/`, `generation/`, `eval/`, `api/`, `providers/`, `db/`.
- LLM, embedding and reranking providers always behind interfaces in `providers/`; never call an SDK directly from another layer.
- Configuration via environment variables with pydantic-settings; keep `.env.example` up to date. Never commit `.env` or keys.
- Migrations with Alembic; no `create_all` outside tests.
- Lint and format with `ruff`. Tests with `pytest`.
- Conventional Commits (`feat:`, `fix:`, `test:`, `docs:`, `refactor:`).

## Tests
- The parser is developed test-first, using fixtures in `tests/fixtures/`.
- Tests never call real APIs: use fakes of the `providers/` interfaces.
- Database tests use the docker-compose Postgres (separate test database).
- A stage is not done if `pytest` or `ruff` fail.

## Evaluation
- `eval/golden.jsonl` is written and reviewed by hand. Candidate questions may be suggested, never added without review.
- Evaluation results are published as they come out. Never tune the dataset to improve the numbers.

## Boundaries
- Only use the open-source sample repository chosen in stage 0 (license documented in the README). No proprietary code.
- Mask secrets before sending code to any LLM (see DESIGN.md §4.4).
- No push or destructive git operations unless explicitly requested.
