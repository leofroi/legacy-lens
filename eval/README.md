# Evaluation dataset

`golden.jsonl` holds the hand-written questions: one JSON object per line. Every question is
written or reviewed by a person; `examples.jsonl` only shows the format and is never scored
for the published results.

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
```

Write questions from the code, before looking at what the search returns for them, and do not
change them afterwards to improve the numbers.

## Scoring

Config A returns line windows and B returns code units, so a hit is decided by lines for both:
a chunk covers a relevant unit when they overlap in at least half of the shorter of the two.
A file summary spans every line of its file but contains only a description, so it counts only
when the relevant unit is the file itself (`login.asp#login.asp`). A unit split into parts
counts once, at its best rank.
