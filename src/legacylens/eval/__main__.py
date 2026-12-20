"""CLI: python -m legacylens.eval find REPO TEXT | validate | run --config A B [--final]
| answer --config B | verify FILE"""

import argparse
import subprocess
from collections import Counter
from datetime import date
from pathlib import Path

from sqlalchemy.orm import Session

from legacylens.config import get_settings
from legacylens.db.session import get_engine
from legacylens.eval.answers import (
    AnswersError,
    answer_questions,
    answer_table,
    load_answers,
    summarize_answers,
    verify_saved_answers,
)
from legacylens.eval.golden import GoldenError, find_units, load_golden, resolve_targets
from legacylens.eval.run import CONFIGS, evaluate_retrieval, markdown_table, write_result
from legacylens.providers.base import ProviderError
from legacylens.providers.factory import get_embedder, get_llm
from legacylens.retrieval.vector import NoEmbeddingsError

DEFAULT_GOLDEN = Path("eval/golden.jsonl")
HELDOUT = Path("eval/heldout.jsonl")
"""Test questions kept apart from tuning: scored once, at the end, with --final."""
DEFAULT_OUTPUT = Path("eval/results")
DEFAULT_ANSWERS = Path("eval/answers")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m legacylens.eval",
        description="Measure retrieval against hand-written questions.",
    )
    commands = parser.add_subparsers(dest="command", required=True)
    validate = commands.add_parser("validate", help="check the questions and their unit ids")
    run = commands.add_parser("run", help="score one or more configurations")
    run.add_argument("--config", nargs="+", choices=sorted(CONFIGS), required=True)
    run.add_argument(
        "--final",
        action="store_true",
        help=f"score the held-out set ({HELDOUT}) into {DEFAULT_OUTPUT / 'final'}",
    )
    run.add_argument("--output", type=Path, help=f"default: {DEFAULT_OUTPUT}")
    for command in (validate, run):
        command.add_argument("--golden", type=Path, help=f"default: {DEFAULT_GOLDEN}")
    # No --golden or --final: only the development set is answered.
    answer_cmd = commands.add_parser(
        "answer", help="answer the development questions with the local model and save them"
    )
    answer_cmd.add_argument("--config", nargs="+", choices=sorted(CONFIGS), required=True)
    answer_cmd.add_argument("--output", type=Path, default=DEFAULT_ANSWERS)
    verify_cmd = commands.add_parser(
        "verify", help="check the citations of saved answers again, without generating anything"
    )
    verify_cmd.add_argument("file", type=Path)
    find = commands.add_parser("find", help="look up unit ids by file or procedure name")
    find.add_argument("repo")
    find.add_argument("text")
    args = parser.parse_args(argv)

    if args.command == "find":
        with Session(get_engine()) as session:
            for unit in find_units(session, args.repo, args.text):
                print(f"{unit.unit_id}  (lines {unit.start_line}-{unit.end_line})")
        return 0

    if args.command == "answer":
        return answer(DEFAULT_GOLDEN, args.config, args.output)

    if args.command == "verify":
        return verify(args.file)

    final = args.command == "run" and args.final
    golden: Path = args.golden or (HELDOUT if final else DEFAULT_GOLDEN)
    if args.command == "run":
        is_heldout = golden.resolve() == HELDOUT.resolve()
        if is_heldout and not final:
            print(f"{golden} is the held-out set: it is scored once, at the end, with --final.")
            return 1
        if final and not is_heldout:
            print(f"--final only scores the held-out set ({HELDOUT}).")
            return 1
    if not golden.is_file():
        print(f"No such file: {golden}")
        return 1
    if args.command == "validate":
        return check(golden)
    output: Path = args.output or (DEFAULT_OUTPUT / "final" if final else DEFAULT_OUTPUT)
    return score(golden, args.config, output)


def check(golden: Path) -> int:
    """Validate the format and every unit id, without running any search."""
    try:
        questions = load_golden(golden)
        with Session(get_engine()) as session:
            resolve_targets(session, questions)
    except GoldenError as exc:
        print(f"{type(exc).__name__}: {exc}")
        return 1
    counts = Counter(q.category for q in questions)
    summary = ", ".join(f"{name} {n}" for name, n in sorted(counts.items()))
    print(f"{len(questions)} questions OK ({summary})")
    return 0


def score(golden: Path, configs: list[str], output: Path) -> int:
    try:
        questions = load_golden(golden)
        with Session(get_engine()) as session:
            embedder = get_embedder()
            results = [evaluate_retrieval(session, c, questions, embedder) for c in configs]
            session.commit()  # keeps the question vectors cached
    except (GoldenError, NoEmbeddingsError, ProviderError) as exc:
        print(f"{type(exc).__name__}: {exc}")
        return 1

    for result in results:
        print(f"Saved {write_result(result, output, date.today())}")
    print()
    print(markdown_table(results))
    return 0


def answer(golden: Path, configs: list[str], output: Path) -> int:
    """Generate and save the answers that the judge and the human labels will score."""
    settings = get_settings()
    if settings.llm_provider != "local":
        print("Answers are generated with the local model: set LEGACYLENS_LLM_PROVIDER=local.")
        return 1
    if _git("status", "--porcelain", "--", "src", "uv.lock", str(golden)):
        print("There are uncommitted changes in src, uv.lock or the questions: commit them first,")
        print("so that the commit saved with the answers is the code that produced them.")
        return 1
    commit = _git("rev-parse", "HEAD")
    try:
        questions = load_golden(golden)
        with Session(get_engine()) as session:
            for config in configs:
                path = answer_questions(
                    session,
                    config,
                    questions,
                    get_embedder(),
                    get_llm(),
                    k=settings.retrieval_k,
                    folder=output,
                    day=date.today(),
                    commit=commit,
                    report=lambda line: print(line, flush=True),
                )
                print(f"Saved {path}\n")
                print(answer_table(config, summarize_answers(load_answers(path)["answers"])))
            session.commit()  # keeps the question vectors cached
    except (GoldenError, AnswersError, NoEmbeddingsError) as exc:
        print(f"{type(exc).__name__}: {exc}")
        return 1
    except ProviderError as exc:
        print(f"{type(exc).__name__}: {exc}\nAnswers so far are saved: run again to resume.")
        return 1
    return 0


def verify(file: Path) -> int:
    """Recompute the citations of saved answers; their text is left as it is."""
    if not file.is_file():
        print(f"No such file: {file}")
        return 1
    if _git("status", "--porcelain", "--", "src", "uv.lock"):
        print("There are uncommitted changes in src or uv.lock: commit them first, so that the")
        print("commit saved with the citations is the code that checked them.")
        return 1
    try:
        with Session(get_engine()) as session:
            verify_saved_answers(session, file, commit=_git("rev-parse", "HEAD"))
    except AnswersError as exc:
        print(f"{type(exc).__name__}: {exc}")
        return 1
    saved = load_answers(file)
    print(f"Saved {file}\n")
    print(answer_table(saved["config"]["name"], summarize_answers(saved["answers"])))
    return 0


def _git(*args: str) -> str:
    done = subprocess.run(["git", *args], capture_output=True, text=True, check=True)
    return done.stdout.strip()


if __name__ == "__main__":
    raise SystemExit(main())
