# LegacyLens

[![CI](https://github.com/leofroi/legacy-lens/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/leofroi/legacy-lens/actions/workflows/ci.yml)

> Ask questions about a Classic ASP or VB6 codebase in plain English and get answers that point to the exact file and lines.

Many critical systems still run on Classic ASP and VB6, with no documentation and nobody left who wrote them. LegacyLens indexes that code and answers questions like "where is this checked?" or "what breaks if I change this?", so you can understand it before you migrate it.

Built by a developer who maintains Classic ASP and VB6 code in production.

```mermaid
flowchart LR
    A[ASP / VB6 code] --> B[Chunking by code unit<br/>Sub, Function, ASP block]
    B --> C[Embeddings<br/>Voyage voyage-code-3]
    C --> D[(PostgreSQL + pgvector)]
    Q[Question] --> E[Vector search<br/>top k units]
    D --> E
    E --> F[LLM<br/>local or Claude]
    F --> G[Answer with citations<br/>file and lines]
```

**Status: v1.** Code-aware indexing, vector search, answers with citations and a measured retrieval baseline. Hybrid search, reranking and graph expansion come next (see [Roadmap](#roadmap)).

## What v1 does

- **Code-aware chunking**: splits by `Sub` / `Function` / ASP blocks, with exact line ranges, instead of by character count. Large units are split into overlapping parts.
- **Dependency graph**: includes, calls, and SQL tables read or written, extracted at ingestion.
- **Secret masking** before any code is sent to an embedding model or LLM.
- **Answers with citations** from a local model (free) or Claude, with the retrieved fragments, timings, tokens and cost of every query.
- **Measured, not guessed**: 52 questions checked by hand against the code, a fixed hit rule, a comparison of two chunking strategies, and a test set scored once.

## Quick start

You need [Git](https://git-scm.com), [Docker](https://www.docker.com/products/docker-desktop/), [uv](https://docs.astral.sh/uv/getting-started/installation/) (it installs Python 3.14 for you), [Ollama](https://ollama.com), and a free [Voyage AI](https://dash.voyageai.com) API key for embeddings.

**1. Start the local model.** Set `OLLAMA_CONTEXT_LENGTH=8192` before Ollama starts (on Windows, as a user environment variable, then restart Ollama), so long prompts are not silently truncated. Then:

```bash
ollama pull qwen2.5-coder:7b
```

**2. Set up the project.**

```bash
git clone https://github.com/leofroi/legacy-lens.git
cd legacy-lens
cp .env.example .env        # then put your key in VOYAGE_API_KEY
docker compose up -d        # PostgreSQL 16 + pgvector on localhost:5433
uv sync
uv run alembic upgrade head
uv run python scripts/fetch_sample_repos.py
```

**3. Index the sample codebases.** With Voyage's free limits (3 requests and 10K tokens per minute) the first run takes about 2.5 hours in total. Embeddings are cached, so an interrupted run resumes where it stopped.

```bash
uv run python -m legacylens.ingest ./sample-repos/snitz-forums
uv run python -m legacylens.ingest ./sample-repos/vb6-inventory-parfum
```

**4. Ask a question.** Start the API in one terminal:

```bash
uv run uvicorn legacylens.api.app:app
```

and ask from another one (or use the interactive docs at http://localhost:8000/docs):

```bash
curl -X POST http://localhost:8000/ask -H "Content-Type: application/json" \
  -d '{"question": "Where does the app check the user name and password when someone logs in?", "repo": "vb6-inventory-parfum"}'
```

```powershell
# Windows PowerShell
Invoke-RestMethod -Method Post http://localhost:8000/ask -ContentType "application/json" `
  -Body '{"question": "Where does the app check the user name and password when someone logs in?", "repo": "vb6-inventory-parfum"}'
```

With a GPU of 6 GB the first answer can take several minutes while Ollama loads the model; later ones take about a minute. To answer with Claude instead, set `LEGACYLENS_LLM_PROVIDER=anthropic` in `.env`.

**Run the evaluation and the tests:**

```bash
uv run python -m legacylens.eval run --config A B   # scores and saves to eval/results/
uv run pytest                                        # uses a separate test database
```

## Demo

Three real answers from v1 (config B, `qwen2.5-coder:7b` on a GTX 1660 Ti), shown as returned. The questions come from the development set.

**"How does the bad word filter avoid reading the database every time it filters text?"** (Classic ASP, 40 s)

> The bad word filter avoids reading the database every time it filters text by caching the bad words and their replacements in the application's state. This is done in the `chkBadWords` function [inc_func_common.asp:203-259]. The function first checks if the bad words and replacements are already stored in the application object. If they are not, it queries the database to retrieve the bad words and replacements, stores them in the application object, and then proceeds to filter the text. [...]

Correct, with a valid citation.

**"Where does the app check the user name and password when someone logs in?"** (VB6, 406 s: it was asked first, and most of that time went to loading the model)

> The app checks the user name and password when someone logs in in the `cmdOK_Click` event handler of the `frmLogin` form [frmLogin.frm:92-115]. This handler calls the `isLogin` function with the user name and password from the form's text boxes.

Correct. The model shortened the path (`frmLogin.frm` instead of `Forms/frmLogin.frm`). Only one indexed file matches, so the citation check completes the path and reports the citation as `verified`, with `normalized: true`.

**"If I change how perfume stock is updated in the database, which screens are affected?"** (VB6, 72 s)

> The screens affected by changing how perfume stock is updated in the database include:
> - **FrmParfum.frm**: This form is likely used for managing parfum items, including updating stock. [...]
> - **FrmInput.frm**: [...] might handle input operations that could be impacted by changes to stock updates.
> - **FrmOutput.frm**: [...]

Mostly wrong, and it shows the main limitation of v1. The real callers of `update_parfum_stok` are the save button of `FrmOutput` and the save and edit buttons of `FrmKecelakaan` (damaged items). The answer guesses ("likely", "might"), misses `FrmKecelakaan`, and cites nothing. See [Limitations](#limitations).

## Evaluation

Retrieval is scored against questions reviewed by hand, each answer checked against the code, in four categories: **locate** ("where is...?"), **explain** ("how does... work?"), **impact** ("what breaks if...?") and **data** ("which code touches table X?"). Each question lists every code unit needed to answer it. The rules, the hit criterion and every metric are in [eval/README.md](eval/README.md) and [docs/DESIGN.md §8](docs/DESIGN.md).

The questions are split in two sets:

| Set | File | Questions | locate | explain | impact | data | Use |
|---|---|---|---|---|---|---|---|
| Development | `eval/golden.jsonl` | 28 | 7 | 7 | 7 | 7 | Tuning and per-question analysis |
| Test | `eval/heldout.jsonl` | 24 | 6 | 6 | 6 | 6 | Scored once, at the end |

With 7 questions per category, one question moves a category average by about 0.14: read the per-category numbers as trends, not small differences.

### A vs. B on the development set (28 questions)

Config A splits code into fixed windows of about 800 tokens; config B splits it by code unit. Both use vector search only (Voyage `voyage-code-3`), top 10.

| Config | Chunking | Recall@5 | Recall@5 norm | Hit rate@5 | Recall@10 | MRR | nDCG@10 |
|---|---|---|---|---|---|---|---|
| A | Fixed windows | 0.60 | 0.60 | 0.82 | 0.79 | 0.63 | 0.61 |
| B | Code units | 0.68 | 0.68 | 0.93 | 0.77 | 0.76 | 0.68 |

- **Recall@5**: share of the relevant units found in the top 5.
- **Recall@5 norm**: the same, divided by `min(5, relevant units)`, so questions with many relevant units can still reach 1.
- **Hit rate@5**: share of questions with at least one relevant unit in the top 5.

### Baseline: config B by category (development set)

| Category | n | Recall@5 | Recall@5 norm | Hit rate@5 | Recall@10 | MRR | nDCG@10 |
|---|---|---|---|---|---|---|---|
| locate | 7 | 0.93 | 0.93 | 1.00 | 0.93 | 0.75 | 0.77 |
| explain | 7 | 0.93 | 0.93 | 1.00 | 0.93 | 1.00 | 0.94 |
| impact | 7 | 0.37 | 0.38 | 0.86 | 0.51 | 0.58 | 0.45 |
| data | 7 | 0.50 | 0.50 | 0.86 | 0.71 | 0.71 | 0.58 |
| **all** | **28** | **0.68** | **0.68** | **0.93** | **0.77** | **0.76** | **0.68** |

### Development vs. test

The test set was scored once, after the numbers above were final, and is published as it came out.

| Config | Set | n | Recall@5 | Recall@5 norm | Hit rate@5 | Recall@10 | MRR | nDCG@10 |
|---|---|---|---|---|---|---|---|---|
| A | dev | 28 | 0.60 | 0.60 | 0.82 | 0.79 | 0.63 | 0.61 |
| A | test | 24 | 0.67 | 0.70 | 0.88 | 0.77 | 0.79 | 0.70 |
| B | dev | 28 | 0.68 | 0.68 | 0.93 | 0.77 | 0.76 | 0.68 |
| B | test | 24 | 0.63 | 0.65 | 0.92 | 0.77 | 0.76 | 0.69 |

Config B by category, dev vs. test:

| Category | Recall@5 dev | Recall@5 test | Hit rate@5 dev | Hit rate@5 test | MRR dev | MRR test |
|---|---|---|---|---|---|---|
| locate | 0.93 | 0.86 | 1.00 | 1.00 | 0.75 | 1.00 |
| explain | 0.93 | 0.62 | 1.00 | 0.83 | 1.00 | 0.60 |
| impact | 0.37 | 0.43 | 0.86 | 1.00 | 0.58 | 0.76 |
| data | 0.50 | 0.61 | 0.86 | 0.83 | 0.71 | 0.69 |

**What holds and what does not.** On the test set, B keeps its lead in hit rate@5 (0.92 vs. 0.88) but not in Recall@5, where A is ahead (0.67 vs. 0.63). The clear win of B on "explain" questions in development (0.93 vs. 0.57) shrinks on the test set (0.62 vs. 0.44). With 6 to 7 questions per category these gaps are within noise, so v1 does not show that chunking by code unit retrieves better than fixed windows overall. B stays the default because it gives the model whole procedures with their names, and hybrid search and graph expansion build on units, not windows.

### Do the answers cite their sources?

The prompt asks for a citation behind every claim, as `[file:lines]`. These are the 28 development questions answered once with config B and `qwen2.5-coder:7b` (top 8 fragments), with every citation checked by code. The answers are saved in [eval/answers/2026-12-19_B.json](eval/answers/2026-12-19_B.json).

| Category | n | Cites as asked | Only by fragment number | No citations |
|---|---|---|---|---|
| locate | 7 | 43% | 57% | 0% |
| explain | 7 | 14% | 71% | 14% |
| impact | 7 | 29% | 43% | 29% |
| data | 7 | 57% | 29% | 14% |
| **all** | **28** | **36%** | **50%** | **14%** |

**The model ignores the requested format more often than it follows it.** Only 10 of the 28 answers cite a file and its lines. Another 14 cite only the number of a fragment, such as `[1]`, and 4 cite nothing.

All 43 citations are `verified` (14 by path, 29 by number), but that number alone would be misleading. It says nothing about the 4 answers without citations, and a fragment number is valid whenever that fragment was sent. It also does not say that the cited lines support the claim.

**This is the reason for stage 7.** Asking for citations in the prompt is not enough, and checking them afterwards only measures the problem. Stage 7 makes them mandatory. The prompt was not changed after seeing this result, so config B remains a fair baseline.

### Not measured yet

Answer quality (faithfulness and correctness, scored by an LLM judge checked against 28 hand-labeled answers: every config B answer to the development set).

## Limitations

**Impact and data questions.** B usually finds the function or the table a question is about (hit rate@5 of 0.83 to 1.00), but not all the code around it: its Recall@5 is 0.37 and 0.43 for impact (dev and test) and 0.50 and 0.61 for data, against 0.93 and 0.86 for locate. The reasons:

- The callers of a function do not look like the function. A question about `update_parfum_stok` matches `update_parfum_stok` itself, while the event handlers that call it are long and mostly about other things.
- Table names appear inside SQL strings in long event handlers and ASP pages. One page block of `post_info.asp` is 1,700 lines long: it is split into parts, and the few lines that write a table sit among unrelated code in each part's embedding.
- Vector search has no notion of "who calls this" or "who writes this table", even though the ingestion already extracts those edges.

**Next improvement:** use what the index already knows. Hybrid search (stage 4) adds exact matching of identifiers and table names, and graph expansion (stage 6) adds the callers and the readers or writers of a table, one hop away, within a token budget. Both will be scored as configs C to F against the same questions.

**Other limitations:**

- **Slow local answers.** `qwen2.5-coder:7b` does not fit entirely in a 6 GB GPU: an answer takes about a minute, and the first one several minutes. `LEGACYLENS_LOCAL_LLM_TIMEOUT_S` (600 s by default) sets how long to wait.
- **Citations are checked, not enforced.** Only 36% of the answers cite in the requested format ([results](#do-the-answers-cite-their-sources)). Code labels each citation as `verified`, `not_in_context` or `invalid`, completes shortened paths when only one file matches, resolves fragment numbers such as `[1]` to their file and lines (`cited_by: "fragment_number"`), and flags answers that cite nothing. It does not reject or retry them. `verified` means the model was given those lines, not that they support the claim.
- **Call resolution is heuristic.** Calls are matched by name, so duplicated names and dynamic `Execute` can be resolved wrongly; each edge stores a confidence.
- **Small evaluation set.** 6 to 7 questions per category; differences under about 0.15 in a category can be noise, as the dev vs. test comparison shows.
- **The test set has been seen once.** Configs C to F will also be scored on it, but only by their averages; per-question test results are not used for tuning.

## Roadmap

| Stage | What | Config |
|---|---|---|
| 4 | Hybrid search: full-text + trigram on identifiers, fused with RRF | C |
| 5 | Reranking | D |
| 6 | Contextual summaries per unit, then 1-hop graph expansion | E, F |
| 7 | Mandatory, verified citations ([why](#do-the-answers-cite-their-sources)) and a "no evidence found" threshold | |
| 8 | `POST /modernize`: a Python/FastAPI version of a function with tests, assumptions and risks | |
| 9 | Web UI, architecture diagram and demo video | |

## Design

Architecture, data model, retrieval and evaluation decisions are in [docs/DESIGN.md](docs/DESIGN.md) (Spanish for now) and the stage plan in [docs/PLAN.md](docs/PLAN.md).

## Sample codebases

LegacyLens is developed and evaluated against two open-source codebases. They are not vendored in this repo: `scripts/fetch_sample_repos.py` clones them into `sample-repos/` at a pinned commit.

| Codebase | Language | License |
|---|---|---|
| [Snitz Forums 2000 (speedball-pro)](https://github.com/gavincox/snitz-speedball-pro) | Classic ASP / VBScript | GPL-2.0 |
| [vb6-inventory-parfum](https://github.com/xxdoc/vb6-inventory-parfum) | Visual Basic 6 + MySQL | GPL-2.0 |

## License

MIT
