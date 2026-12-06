"""Embedding step with a fake embedder: what is embedded, and what the cache saves."""

import shutil
from pathlib import Path

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from fakes import FakeEmbedder
from legacylens.db.models import CodeUnitRow, EmbeddingCacheRow, WindowChunkRow
from legacylens.ingest.embedding import embed_repository, unit_text
from legacylens.ingest.pipeline import ingest_repository
from legacylens.providers.base import Embeddings, ProviderError

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


@pytest.fixture
def repo_dir(tmp_path: Path) -> Path:
    target = tmp_path / "shop"
    shutil.copytree(FIXTURES / "asp", target)
    return target


def missing_vectors(session: Session) -> int:
    units = session.scalar(
        select(func.count()).select_from(CodeUnitRow).where(CodeUnitRow.embedding.is_(None))
    )
    windows = session.scalar(
        select(func.count()).select_from(WindowChunkRow).where(WindowChunkRow.embedding.is_(None))
    )
    return (units or 0) + (windows or 0)


def test_embeds_every_unit_and_window(db_session: Session, repo_dir: Path) -> None:
    ingest_repository(db_session, repo_dir)
    embedder = FakeEmbedder()

    report = embed_repository(db_session, "shop", embedder, batch_size=4)

    assert (report.units, report.windows) == (18, 5)
    assert report.cache_hits == 0
    assert report.texts_sent == 23
    assert all(len(batch) <= 4 for batch in embedder.calls)
    assert report.tokens > 0
    assert missing_vectors(db_session) == 0


def test_second_run_has_nothing_to_do(db_session: Session, repo_dir: Path) -> None:
    ingest_repository(db_session, repo_dir)
    embed_repository(db_session, "shop", FakeEmbedder())
    embedder = FakeEmbedder()

    report = embed_repository(db_session, "shop", embedder)

    assert report.units == report.windows == 0
    assert embedder.calls == []


def test_rewritten_file_reuses_cached_vectors_for_unchanged_text(
    db_session: Session, repo_dir: Path
) -> None:
    ingest_repository(db_session, repo_dir)
    embed_repository(db_session, "shop", FakeEmbedder())
    page = repo_dir / "admin" / "report.asp"
    page.write_text(page.read_text("utf-8") + "\n<p>footer</p>\n", encoding="utf-8")
    ingest_repository(db_session, repo_dir)
    embedder = FakeEmbedder()

    report = embed_repository(db_session, "shop", embedder)

    # The file's units were rewritten (new ids), but only text that changed goes to the API.
    sent = [text for batch in embedder.calls for text in batch]
    assert report.cache_hits > 0
    assert report.texts_sent == len(sent) < report.units + report.windows
    assert all("admin/report.asp" in text for text in sent)
    assert missing_vectors(db_session) == 0


def test_cache_is_per_model(db_session: Session, repo_dir: Path) -> None:
    ingest_repository(db_session, repo_dir)
    embed_repository(db_session, "shop", FakeEmbedder())

    models = db_session.scalars(select(EmbeddingCacheRow.model).distinct()).all()
    assert models == ["fake-embedder"]


def test_later_parts_repeat_the_signature() -> None:
    unit = CodeUnitRow(
        kind="procedure",
        name="SaveOrder",
        signature="Sub SaveOrder(id)",
        part=2,
        content="  rs.Update\nEnd Sub",
        start_line=40,
        end_line=41,
        content_hash="h",
    )

    text = unit_text("orders.asp", unit)

    assert (
        text
        == "File: orders.asp\nprocedure SaveOrder (part 2)\nSub SaveOrder(id)\n  rs.Update\nEnd Sub"
    )


def test_wrong_vector_size_is_a_provider_error(db_session: Session, repo_dir: Path) -> None:
    class ShortVectors(FakeEmbedder):
        def embed(self, texts, input_type) -> Embeddings:
            return Embeddings(vectors=[[0.0] * 8 for _ in texts], tokens=1)

    ingest_repository(db_session, repo_dir)

    with pytest.raises(ProviderError, match="1024"):
        embed_repository(db_session, "shop", ShortVectors())
