"""CLI: python -m legacylens.eval find REPO TEXT | validate | run --config A B"""

import argparse
from collections import Counter
from datetime import date
from pathlib import Path

from sqlalchemy.orm import Session

from legacylens.db.session import get_engine
from legacylens.eval.golden import GoldenError, find_units, load_golden, resolve_targets
from legacylens.eval.run import CONFIGS, evaluate_retrieval, markdown_table, write_result
from legacylens.providers.base import ProviderError
from legacylens.providers.factory import get_embedder
from legacylens.retrieval.vector import NoEmbeddingsError

DEFAULT_GOLDEN = Path("eval/golden.jsonl")
DEFAULT_OUTPUT = Path("eval/results")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m legacylens.eval",
        description="Measure retrieval against hand-written questions.",
    )
    commands = parser.add_subparsers(dest="command", required=True)
    validate = commands.add_parser("validate", help="check the questions and their unit ids")
    run = commands.add_parser("run", help="score one or more configurations")
    run.add_argument("--config", nargs="+", choices=sorted(CONFIGS), required=True)
    run.add_argument("--output", type=Path, default=DEFAULT_OUTPUT, help="default: %(default)s")
    for command in (validate, run):
        command.add_argument(
            "--golden", type=Path, default=DEFAULT_GOLDEN, help="default: %(default)s"
        )
    find = commands.add_parser("find", help="look up unit ids by file or procedure name")
    find.add_argument("repo")
    find.add_argument("text")
    args = parser.parse_args(argv)

    if args.command == "find":
        with Session(get_engine()) as session:
            for unit in find_units(session, args.repo, args.text):
                print(f"{unit.unit_id}  (lines {unit.start_line}-{unit.end_line})")
        return 0
    if not args.golden.is_file():
        print(f"No such file: {args.golden}")
        return 1
    try:
        questions = load_golden(args.golden)
        with Session(get_engine()) as session:
            if args.command == "validate":
                resolve_targets(session, questions)
                counts = Counter(q.category for q in questions)
                summary = ", ".join(f"{name} {n}" for name, n in sorted(counts.items()))
                print(f"{len(questions)} questions OK ({summary})")
                return 0
            embedder = get_embedder()
            results = [evaluate_retrieval(session, c, questions, embedder) for c in args.config]
            session.commit()  # keeps the question vectors cached
    except (GoldenError, NoEmbeddingsError, ProviderError) as exc:
        print(f"{type(exc).__name__}: {exc}")
        return 1

    for result in results:
        print(f"Saved {write_result(result, args.output, date.today())}")
    print()
    print(markdown_table(results))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
