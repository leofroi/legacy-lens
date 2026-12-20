"""POST /ask end to end with fake providers and the test database."""

import shutil
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from fakes import FakeEmbedder, FakeLLM
from legacylens.api import ask as ask_api
from legacylens.api.app import create_app
from legacylens.db.models import QueryLog
from legacylens.ingest.embedding import embed_repository
from legacylens.ingest.pipeline import ingest_repository
from legacylens.providers.base import Completion, Pricing, ProviderError
from legacylens.providers.factory import get_llm

FIXTURES = Path(__file__).resolve().parent / "fixtures"


@pytest.fixture
def llm() -> FakeLLM:
    return FakeLLM()


@pytest.fixture
def api(
    db_session: Session, llm: FakeLLM, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[TestClient]:
    # Paid prices, so the cost is visible whatever provider the settings pick.
    monkeypatch.setattr(ask_api, "llm_pricing", lambda: Pricing(0.10, 0.50))
    shutil.copytree(FIXTURES / "asp", tmp_path / "shop")
    ingest_repository(db_session, tmp_path / "shop")
    embedder = FakeEmbedder()
    embed_repository(db_session, "shop", embedder)

    app = create_app()
    app.dependency_overrides[ask_api.get_session] = lambda: db_session
    app.dependency_overrides[ask_api._embedder] = lambda: embedder
    app.dependency_overrides[get_llm] = lambda: llm
    with TestClient(app) as client:
        yield client


def test_answer_has_citations_chunks_timings_and_cost(
    api: TestClient, db_session: Session, llm: FakeLLM
) -> None:
    response = api.post("/ask", json={"question": "SaveOrder total", "repo": "shop"})

    assert response.status_code == 200
    body = response.json()
    top = body["chunks"][0]
    assert "SaveOrder" in top["content"]
    assert body["citations"] == [
        {
            "cited_path": top["path"],
            "path": top["path"],
            "start_line": top["start_line"],
            "end_line": top["end_line"],
            "status": "verified",
            "normalized": False,
            "cited_by": "path",
        }
    ]
    assert body["no_citations"] is False
    assert set(body["timings_ms"]) == {"embed_query", "retrieve", "generate", "total"}
    assert body["tokens"]["input"] > 0
    assert body["cost_usd"] > 0
    assert body["model"] == "fake-llm"
    # The prompt carries the fragments with their locations.
    system, prompt = llm.prompts[0]
    assert "[1] " + f"{top['path']}:{top['start_line']}-{top['end_line']}" in prompt
    assert "Question: SaveOrder total" in prompt
    assert "Cite" in system


def test_question_is_logged(api: TestClient, db_session: Session) -> None:
    body = api.post(
        "/ask", json={"question": "Who calls FormatMoney?", "repo": "shop", "k": 3}
    ).json()

    log = db_session.get(QueryLog, body["query_log_id"])
    assert log is not None
    assert log.question == "Who calls FormatMoney?"
    assert log.config["strategy"] == "units"
    assert log.config["k"] == 3
    assert len(log.retrieved) == 3
    assert log.tokens_in == body["tokens"]["input"]
    assert float(log.cost_usd) == pytest.approx(body["cost_usd"], abs=1e-6)
    assert log.timings_ms["total"] >= log.timings_ms["generate"]


def test_windows_strategy_returns_window_chunks(api: TestClient) -> None:
    body = api.post(
        "/ask", json={"question": "Where is SaveOrder?", "repo": "shop", "strategy": "windows"}
    ).json()

    assert {c["source"] for c in body["chunks"]} == {"window"}
    assert body["citations"][0]["status"] == "verified"


def test_citations_are_verified_without_changing_the_answer(
    api: TestClient, llm: FakeLLM, monkeypatch: pytest.MonkeyPatch
) -> None:
    # admin/report.asp is the only report.asp in the index; orders.asp exists but has no
    # line 9999; payments.asp does not exist.
    answer = "See [report.asp:1], [orders.asp:9999] and [payments.asp:1-5]."
    monkeypatch.setattr(
        llm, "complete", lambda system, prompt: Completion(answer, 100, 10, "end_turn")
    )

    body = api.post("/ask", json={"question": "SaveOrder total", "repo": "shop", "k": 1}).json()

    assert body["answer"] == answer
    assert body["no_citations"] is False
    assert [(c["path"], c["status"], c["normalized"]) for c in body["citations"]] == [
        ("admin/report.asp", "not_in_context", True),
        ("orders.asp", "invalid", False),
        (None, "invalid", False),
    ]


def test_fragment_number_is_a_citation(
    api: TestClient, llm: FakeLLM, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        llm, "complete", lambda system, prompt: Completion("See [2].", 100, 10, "end_turn")
    )

    body = api.post("/ask", json={"question": "SaveOrder total", "repo": "shop", "k": 3}).json()

    second = body["chunks"][1]
    (citation,) = body["citations"]
    assert citation["cited_by"] == "fragment_number"
    assert [citation[key] for key in ("path", "start_line", "end_line")] == [
        second[key] for key in ("path", "start_line", "end_line")
    ]
    assert body["no_citations"] is False


def test_answer_without_citations_is_flagged(
    api: TestClient, llm: FakeLLM, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        llm,
        "complete",
        lambda system, prompt: Completion("It is in orders.asp.", 100, 10, "end_turn"),
    )

    body = api.post("/ask", json={"question": "Where is SaveOrder?", "repo": "shop"}).json()

    assert body["citations"] == []
    assert body["no_citations"] is True


def test_citations_are_not_resolved_against_other_repositories(
    api: TestClient,
    db_session: Session,
    llm: FakeLLM,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    shutil.copytree(FIXTURES / "vb6", tmp_path / "vb6shop")
    ingest_repository(db_session, tmp_path / "vb6shop")
    monkeypatch.setattr(
        llm, "complete", lambda system, prompt: Completion("[FrmOrders.frm:1]", 100, 10, "end_turn")
    )

    body = api.post("/ask", json={"question": "Where is SaveOrder?", "repo": "shop"}).json()

    assert body["citations"][0]["status"] == "invalid"


def test_unknown_repository_is_404(api: TestClient) -> None:
    response = api.post("/ask", json={"question": "anything here?", "repo": "nope"})

    assert response.status_code == 404


def test_repository_without_embeddings_is_409(
    api: TestClient, db_session: Session, tmp_path: Path
) -> None:
    shutil.copytree(FIXTURES / "vb6", tmp_path / "vb6shop")
    ingest_repository(db_session, tmp_path / "vb6shop")

    response = api.post("/ask", json={"question": "what does the form do?", "repo": "vb6shop"})

    assert response.status_code == 409


def test_provider_failure_is_502_and_not_logged(
    api: TestClient, db_session: Session, llm: FakeLLM, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(system: str, prompt: str) -> Completion:
        raise ProviderError("Anthropic returned 529: overloaded")

    monkeypatch.setattr(llm, "complete", fail)

    response = api.post("/ask", json={"question": "Where is SaveOrder?", "repo": "shop"})

    assert response.status_code == 502
    assert db_session.scalars(select(QueryLog)).all() == []


def test_refusal_returns_a_fixed_answer(
    api: TestClient, llm: FakeLLM, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        llm, "complete", lambda system, prompt: Completion("", 100, 0, stop_reason="refusal")
    )

    body = api.post("/ask", json={"question": "Where is SaveOrder?", "repo": "shop"}).json()

    assert body["answer"] == "The model declined to answer this question."
    assert body["citations"] == []


def test_fragments_beyond_the_context_budget_are_left_out(
    api: TestClient, db_session: Session, llm: FakeLLM
) -> None:
    llm.context_tokens = llm.max_output_tokens + 700  # room for ~1,000 characters of code

    body = api.post("/ask", json={"question": "SaveOrder total", "repo": "shop", "k": 8}).json()

    sent = len(body["chunks"])
    assert body["chunks_dropped"] == 8 - sent > 0
    _, prompt = llm.prompts[0]
    assert f"[{sent}] " in prompt
    assert f"[{sent + 1}] " not in prompt
    log = db_session.get(QueryLog, body["query_log_id"])
    assert log is not None
    assert log.config["chunks_dropped"] == 8 - sent
    assert [r["in_prompt"] for r in log.retrieved] == [True] * sent + [False] * (8 - sent)
