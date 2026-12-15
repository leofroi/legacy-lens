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
