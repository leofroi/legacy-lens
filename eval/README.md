# Evaluation dataset

The questions are hand-written, one JSON object per line, in two files. Every question is
written or reviewed by a person.

- `golden.jsonl` (28 questions): the development set. The system is tuned only against it.
- `heldout.jsonl` (24 questions): the test set. It is scored once, at the end, with `--final`,
  and its results are published as they come out. `run` refuses it otherwise.

`examples.jsonl` only shows the format and is never scored for the published results.

| Field | Meaning |
|---|---|
| `id` | Unique, for example `locate-01` |
| `repo` | Indexed repository: `snitz-forums` or `vb6-inventory-parfum` |
| `category` | `locate` (where is...?), `explain` (what does... do?), `impact` (what breaks if...?) or `data` (what touches table X?) |
| `question` | As a developer would ask it. Avoid copying the procedure name unless that is the point |
| `relevant` | Every unit needed to answer, as `path#unit name` |
| `reference_answer` | One to three sentences, checked against the code |

```bash
uv run python -m legacylens.eval find snitz-forums chkuser   # look up unit ids and lines
uv run python -m legacylens.eval validate                    # check the format and every id
uv run python -m legacylens.eval run --config A B            # score and save to eval/results/
uv run python -m legacylens.eval validate --golden eval/heldout.jsonl  # check the test set
uv run python -m legacylens.eval run --config A B --final    # once, at the end: eval/results/final/
```

## Saved answers

```bash
uv run python -m legacylens.eval answer --config B           # answer with the local model
uv run python -m legacylens.eval verify eval/answers/2026-12-19_B.json  # check its citations again
```

Answers the development questions the same way `POST /ask` does and saves them to
`eval/answers/<date>_<config>.json`, with the config, the model, the date and the commit of the
code. The judge and the human labels score that file, so nothing is generated twice. It saves
after each answer: if it stops, run it again to resume. A finished file is never generated again.

Fragments are stored by location and SHA-256, without their code, which belongs to the sample
repositories.

`verify` recomputes the citations from the saved text and fragments, for when the citation check
changes. It generates nothing and leaves the answers as they are. The file keeps both commits:
`code_commit` wrote the answers and `citations_commit` checked their citations.

Both commands print a table, overall and per category, with two separate things:

- **How each answer cites** (adds up to 100%): in the requested format, `[file:lines]`; only by
  fragment number, such as `[1]`; or not at all.
- **How good the citations are**, whatever their format: the share that is `verified`,
  `not_in_context` or `invalid` ([docs/DESIGN.md §7](../docs/DESIGN.md)). A fragment number is
  `verified` whenever that fragment was sent, so it proves less than a path with lines.

The table also has the p50 and p95 latency.

## Writing questions

Write questions from the code, before looking at what the search returns for them, and do not
change them afterwards to improve the numbers.

## Scoring

Config A returns line windows and B returns code units, so a hit is decided by lines for both:
a chunk covers a relevant unit when they overlap in at least half of the shorter of the two.
A file summary spans every line of its file but contains only a description, so it counts only
when the relevant unit is the file itself (`login.asp#login.asp`). A unit split into parts
counts once, at its best rank.

| Metric | Per question |
|---|---|
| Recall@5, Recall@10 | Relevant units found in the top k, divided by all relevant units |
| Recall@5 norm | Relevant units in the top 5, divided by `min(5, relevant units)`; equals Recall@5 with five units or fewer, and has no ceiling below 1 with more |
| Hit rate@5 | 1 if at least one relevant unit is in the top 5, else 0 |
| MRR | 1 / rank of the first relevant unit (0 if none is in the top 10) |
| nDCG@10 | Rewards relevant units ranked higher, against the best possible order |

Every metric is averaged over the questions, overall and by category.
