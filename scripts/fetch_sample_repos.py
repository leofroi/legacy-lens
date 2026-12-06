"""Download the open-source sample codebases into sample-repos/ (git-ignored).

Each repo is pinned to an exact commit so ingestion and evaluation results are
reproducible. Run from the project root:

    uv run python scripts/fetch_sample_repos.py
"""

import subprocess
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TARGET_DIR = ROOT / "sample-repos"


@dataclass(frozen=True)
class SampleRepo:
    name: str
    url: str
    commit: str
    license: str


SAMPLE_REPOS: tuple[SampleRepo, ...] = (
    SampleRepo(
        name="snitz-forums",
        url="https://github.com/gavincox/snitz-speedball-pro.git",
        commit="0a014024a01a5f48af8bef2211fc8643024ea299",
        license="GPL-2.0",
    ),
    SampleRepo(
        name="vb6-inventory-parfum",
        url="https://github.com/xxdoc/vb6-inventory-parfum.git",
        commit="24d368d8b929d9f689102b0297be07c4d290a8c6",
        license="GPL-2.0",
    ),
)


def git(*args: str, cwd: Path | None = None) -> str:
    result = subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True)
    return result.stdout.strip()


def fetch(repo: SampleRepo) -> None:
    dest = TARGET_DIR / repo.name
    if not dest.exists():
        # Keep the sources byte-for-byte (no CRLF conversion): line numbers and
        # hashes must match what is published upstream.
        git("clone", "--quiet", "--no-checkout", "-c", "core.autocrlf=false", repo.url, str(dest))
    else:
        git("fetch", "--quiet", "origin", cwd=dest)
    git("checkout", "--quiet", "--detach", repo.commit, cwd=dest)
    head = git("rev-parse", "HEAD", cwd=dest)
    print(f"{repo.name}: {head[:12]} ({repo.license}) -> {dest.relative_to(ROOT)}")


def main() -> None:
    TARGET_DIR.mkdir(exist_ok=True)
    for repo in SAMPLE_REPOS:
        fetch(repo)


if __name__ == "__main__":
    main()
