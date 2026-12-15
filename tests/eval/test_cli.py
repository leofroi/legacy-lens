"""The held-out test set is only scored with --final (DESIGN.md §8.1)."""

from pathlib import Path

import pytest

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
