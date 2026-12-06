"""CLI: python -m legacylens.ingest <path> [--name NAME] [--max-tokens N]"""

import argparse
from pathlib import Path

from sqlalchemy.orm import Session

from legacylens.config import get_settings
from legacylens.db.session import get_engine
from legacylens.ingest.pipeline import IngestReport, ingest_repository


def main(argv: list[str] | None = None) -> int:
    settings = get_settings()
    parser = argparse.ArgumentParser(
        prog="python -m legacylens.ingest",
        description="Index a Classic ASP / VB6 repository (parsing, masking, dependency graph).",
    )
    parser.add_argument("path", type=Path, help="repository folder")
    parser.add_argument("--name", help="repository name (default: folder name)")
    parser.add_argument(
        "--max-tokens",
        type=int,
        default=settings.max_unit_tokens,
        help="split code units above this estimated size (default: %(default)s)",
    )
    args = parser.parse_args(argv)

    if not args.path.is_dir():
        parser.error(f"not a directory: {args.path}")

    with Session(get_engine()) as session, session.begin():
        report = ingest_repository(session, args.path, args.name, args.max_tokens)
    print(format_report(report))
    return 0


def format_report(report: IngestReport) -> str:
    lines = [
        f"Repository: {report.repo_name}  ({report.seconds:.1f}s)",
        f"Files: {report.files_parsed} written, {report.files_unchanged} unchanged, "
        f"{report.files_removed} removed",
        "",
        "Units by kind:",
        *_table(report.units_by_kind),
        "",
        "Edges by type:",
        *_table(report.edges_by_type),
        "",
        f"Secrets masked: {report.masked_secrets}",
        f"Unresolved includes: {len(report.unresolved_includes)}",
        *(f"  {path}:{line} -> {target}" for path, line, target in report.unresolved_includes),
    ]
    if report.skipped:
        skipped = ", ".join(f"{ext} {n}" for ext, n in report.skipped.most_common())
        lines.append(f"Skipped (unsupported): {skipped}")
    return "\n".join(lines)


def _table(counts: dict[str, int]) -> list[str]:
    total = sum(counts.values())
    rows = [f"  {key:<14} {value:>6}" for key, value in sorted(counts.items())]
    return [*rows, f"  {'total':<14} {total:>6}"]


if __name__ == "__main__":
    raise SystemExit(main())
