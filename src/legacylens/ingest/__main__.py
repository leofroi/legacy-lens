"""CLI: python -m legacylens.ingest <path> [--name NAME] [--max-tokens N] [--no-embed]"""

import argparse
from pathlib import Path

from sqlalchemy.orm import Session

from legacylens.config import get_settings
from legacylens.db.session import get_engine
from legacylens.ingest.embedding import EmbedReport, embed_repository
from legacylens.ingest.pipeline import IngestReport, ingest_repository
from legacylens.providers.base import ProviderError
from legacylens.providers.factory import embedding_pricing, get_embedder


def main(argv: list[str] | None = None) -> int:
    settings = get_settings()
    parser = argparse.ArgumentParser(
        prog="python -m legacylens.ingest",
        description="Index a Classic ASP / VB6 repository: parsing, masking, dependency graph "
        "and embeddings.",
    )
    parser.add_argument("path", type=Path, help="repository folder")
    parser.add_argument("--name", help="repository name (default: folder name)")
    parser.add_argument(
        "--max-tokens",
        type=int,
        default=settings.max_unit_tokens,
        help="split code units above this estimated size (default: %(default)s)",
    )
    parser.add_argument(
        "--no-embed",
        action="store_true",
        help="skip embeddings (no network calls; they can be added by a later run)",
    )
    args = parser.parse_args(argv)

    if not args.path.is_dir():
        parser.error(f"not a directory: {args.path}")

    with Session(get_engine()) as session, session.begin():
        report = ingest_repository(
            session,
            args.path,
            args.name,
            args.max_tokens,
            settings.window_tokens,
            settings.window_overlap_tokens,
        )
    print(format_report(report))
    if args.no_embed:
        return 0

    print()
    try:
        embedder = get_embedder()
        with Session(get_engine()) as session:
            embedded = embed_repository(
                session, report.repo_name, embedder, checkpoint=session.commit
            )
            session.commit()
    except ProviderError as exc:
        print(f"Embeddings failed: {exc}\nRun again to resume, or use --no-embed.")
        return 1
    print(format_embed_report(embedded, embedder.model))
    return 0


def format_embed_report(report: EmbedReport, model: str) -> str:
    cost = embedding_pricing().cost(report.tokens)
    return "\n".join(
        [
            f"Embeddings ({model}, {report.seconds:.1f}s):",
            f"  pending        units {report.units}, windows {report.windows}",
            f"  from cache     {report.cache_hits}",
            f"  sent to API    {report.texts_sent} texts, {report.tokens} tokens"
            f" (~USD {cost:.4f} at list price)",
        ]
    )


def format_report(report: IngestReport) -> str:
    lines = [
        f"Repository: {report.repo_name}  ({report.seconds:.1f}s)",
        f"Files: {report.files_parsed} written, {report.files_unchanged} unchanged, "
        f"{report.files_removed} removed",
        f"Windows (config A): {report.windows_written} written",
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
