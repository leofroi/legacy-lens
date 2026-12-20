"""The held-out test set is only scored with --final, and never answered (DESIGN.md §8.1)."""

from pathlib import Path

import pytest

from legacylens.config import Settings
from legacylens.eval import __main__ as cli


@pytest.fixture
def workdir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    (tmp_path / "eval").mkdir()
    (tmp_path / "eval" / "golden.jsonl").write_text("", encoding="utf-8")
    (tmp_path / "eval" / "heldout.jsonl").write_text("", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    return tmp_path


def test_run_refuses_the_held_out_set_without_final(
    workdir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code = cli.main(["run", "--config", "A", "--golden", "eval/heldout.jsonl"])

    assert code == 1
    assert "--final" in capsys.readouterr().out


def test_final_only_scores_the_held_out_set(
    workdir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code = cli.main(["run", "--config", "A", "--final", "--golden", "eval/golden.jsonl"])

    assert code == 1
    assert "held-out" in capsys.readouterr().out


def test_final_reads_the_held_out_set_and_writes_apart(
    workdir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: dict[str, Path] = {}

    def fake_score(golden: Path, configs: list[str], output: Path) -> int:
        seen.update(golden=golden, output=output)
        return 0

    monkeypatch.setattr(cli, "score", fake_score)

    assert cli.main(["run", "--config", "A", "--final"]) == 0
    assert seen == {"golden": cli.HELDOUT, "output": cli.DEFAULT_OUTPUT / "final"}


def test_run_uses_golden_by_default(workdir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, Path] = {}

    def fake_score(golden: Path, configs: list[str], output: Path) -> int:
        seen.update(golden=golden, output=output)
        return 0

    monkeypatch.setattr(cli, "score", fake_score)

    assert cli.main(["run", "--config", "A"]) == 0
    assert seen == {"golden": cli.DEFAULT_GOLDEN, "output": cli.DEFAULT_OUTPUT}


@pytest.mark.parametrize("option", [["--golden", "eval/heldout.jsonl"], ["--final"]])
def test_answer_has_no_way_to_read_the_held_out_set(workdir: Path, option: list[str]) -> None:
    with pytest.raises(SystemExit):
        cli.main(["answer", "--config", "B", *option])


def test_answer_reads_the_development_set(workdir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[Path] = []
    monkeypatch.setattr(cli, "answer", lambda golden, configs, output: seen.append(golden) or 0)

    assert cli.main(["answer", "--config", "B"]) == 0
    assert seen == [cli.DEFAULT_GOLDEN]


def test_answer_only_uses_the_local_model(
    workdir: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(cli, "get_settings", lambda: Settings(llm_provider="anthropic"))

    assert cli.main(["answer", "--config", "B"]) == 1
    assert "LEGACYLENS_LLM_PROVIDER=local" in capsys.readouterr().out


def test_answer_needs_committed_code(
    workdir: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # The saved commit must be the code that produced the answers.
    monkeypatch.setattr(cli, "get_settings", lambda: Settings(llm_provider="local"))
    monkeypatch.setattr(cli, "_git", lambda *args: " M src/legacylens/generation/prompt.py")

    assert cli.main(["answer", "--config", "B"]) == 1
    assert "uncommitted" in capsys.readouterr().out


def test_verify_needs_committed_code(
    workdir: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # The saved commit must be the code that checked the citations.
    monkeypatch.setattr(cli, "_git", lambda *args: " M src/legacylens/generation/citations.py")
    saved = workdir / "answers.json"
    saved.write_text("{}", encoding="utf-8")

    assert cli.main(["verify", str(saved)]) == 1
    assert "uncommitted" in capsys.readouterr().out
    assert saved.read_text(encoding="utf-8") == "{}"


def test_verify_reports_a_missing_file(workdir: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["verify", "nope.json"]) == 1
    assert "No such file" in capsys.readouterr().out
