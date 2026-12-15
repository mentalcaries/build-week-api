"""Integration tests for POST /reviews and GET /health."""

import os
from pathlib import Path
import subprocess
from typing import Iterator

from fastapi.testclient import TestClient
import pytest

from app.config import Settings, get_settings
from app.services.git_client import GitCloneError, GitTimeoutError
from app.services.github_url import ParsedGitHubUrl
from main import app


def _run_git(cwd: Path, args: list[str], env: dict[str, str] | None = None) -> None:
    merged_env = os.environ.copy()
    if env:
        merged_env.update(env)
    subprocess.run(
        ["git", *args],
        cwd=cwd,
        env=merged_env,
        check=True,
        capture_output=True,
        text=True,
    )


def _create_bare_sample_repo(
    tmp_path: Path,
    default_branch: str = "main",
    include_readme: bool = True,
) -> Path:
    """Create a local bare Git repo with realistic commits, code, and excluded artifacts."""
    suffix = f"{default_branch}-{'readme' if include_readme else 'noreadme'}"
    work = tmp_path / f"work-{suffix}"
    bare = tmp_path / f"remote-{suffix}.git"
    work.mkdir()

    _run_git(work, ["init", "-b", default_branch])

    # Commit 1: Alice adds Python module (and optionally README)
    if include_readme:
        (work / "README.md").write_text("# Demo Repo\n\nBuilt for evaluation.\n", encoding="utf-8")
    (work / "src").mkdir()
    (work / "src" / "app.py").write_text("def greet():\n    return 'hi'\n", encoding="utf-8")
    _run_git(work, ["add", "."])
    _run_git(
        work,
        ["commit", "-m", "feat: initialize python service", "-m", "Adds entrypoint."],
        env={
            "GIT_AUTHOR_NAME": "Alice",
            "GIT_AUTHOR_EMAIL": "alice@example.com",
            "GIT_COMMITTER_NAME": "Alice",
            "GIT_COMMITTER_EMAIL": "alice@example.com",
            "GIT_AUTHOR_DATE": "2026-12-01T10:00:00Z",
            "GIT_COMMITTER_DATE": "2026-12-01T10:00:00Z",
        },
    )

    # Commit 2: Bob modifies Python module, adds TS, and commits excluded files
    (work / "src" / "app.py").write_text(
        "def greet(name: str) -> str:\n    return f'hi {name}'\n",
        encoding="utf-8",
    )
    (work / "web").mkdir()
    (work / "web" / "index.ts").write_text("console.log('ready');\n", encoding="utf-8")
    (work / "node_modules" / "dep").mkdir(parents=True)
    (work / "node_modules" / "dep" / "index.js").write_text("module.exports = 1;\n", encoding="utf-8")
    (work / "dist").mkdir()
    (work / "dist" / "app.js").write_text("console.log(1);\n", encoding="utf-8")
    (work / "uv.lock").write_text("version = 1\n", encoding="utf-8")
    (work / "web" / "app.min.js").write_text("console.log(1);", encoding="utf-8")
    (work / "logo.png").write_bytes(b"\x89PNG\r\n\x1a\n")
    (work / "big.txt").write_text("A" * 2048, encoding="utf-8")

    _run_git(work, ["add", "."])
    _run_git(
        work,
        ["commit", "-m", "feat: add web client and type annotations"],
        env={
            "GIT_AUTHOR_NAME": "Bob",
            "GIT_AUTHOR_EMAIL": "bob@example.com",
            "GIT_COMMITTER_NAME": "Bob",
            "GIT_COMMITTER_EMAIL": "bob@example.com",
            "GIT_AUTHOR_DATE": "2026-12-02T15:30:00Z",
            "GIT_COMMITTER_DATE": "2026-12-02T15:30:00Z",
        },
    )

    _run_git(tmp_path, ["clone", "--bare", str(work), str(bare)])
    return bare


@pytest.fixture()
def temp_base(tmp_path: Path) -> Iterator[Path]:
    base = tmp_path / "clones"
    base.mkdir()
    yield base


def test_health_endpoint() -> None:
    client = TestClient(app)
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"message": "Server is running"}


def test_post_reviews_rejects_invalid_github_urls() -> None:
    client = TestClient(app)
    for bad_url in [
        "http://github.com/octocat/Hello-World",
        "https://gitlab.com/octocat/Hello-World",
        "file:///tmp/repo",
        "https://github.com/octocat/Hello-World/tree/main",
        "github.com/octocat/Hello-World/tree/main",
    ]:
        response = client.post("/reviews", json={"github_url": bad_url})
        assert response.status_code == 422


def test_post_reviews_returns_summary_only_response_and_deletes_temp_files(
    tmp_path: Path,
    temp_base: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bare_repo = _create_bare_sample_repo(tmp_path, default_branch="main", include_readme=True)

    app.dependency_overrides[get_settings] = lambda: Settings(
        temp_dir_base=str(temp_base),
        max_file_size_bytes=512,
        git_max_commits=10,
    )
    monkeypatch.setattr(
        "app.routers.reviews.parse_github_url",
        lambda _url: ParsedGitHubUrl(
            owner="acme",
            name="demo",
            canonical_url="https://github.com/acme/demo",
            clone_url=str(bare_repo),
        ),
    )

    try:
        client = TestClient(app)
        response = client.post(
            "/reviews",
            json={"github_url": "https://github.com/acme/demo"},
        )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    data = response.json()

    assert set(data.keys()) == {"review_id", "repository", "summary"}
    assert "files" not in data
    assert "file_structure" not in data
    assert "readme" not in data
    assert "commits" not in data
    assert "exclusions" not in data

    assert data["review_id"].startswith("rev_")
    assert len(data["review_id"]) == 16

    assert data["repository"]["url"] == "https://github.com/acme/demo"
    assert data["repository"]["branch"] == "main"
    assert len(data["repository"]["head_commit"]) == 40

    assert data["summary"] == {
        "total_files": 3,
        "primary_languages": ["Python", "TypeScript"],
        "total_commits": 2,
        "unique_authors": 2,
        "readme_present": True,
    }

    assert list(temp_base.iterdir()) == []


def test_post_reviews_reports_readme_present_false_when_missing(
    tmp_path: Path,
    temp_base: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bare_repo = _create_bare_sample_repo(tmp_path, default_branch="main", include_readme=False)

    app.dependency_overrides[get_settings] = lambda: Settings(
        temp_dir_base=str(temp_base),
        max_file_size_bytes=512,
    )
    monkeypatch.setattr(
        "app.routers.reviews.parse_github_url",
        lambda _url: ParsedGitHubUrl(
            owner="acme",
            name="demo",
            canonical_url="https://github.com/acme/demo",
            clone_url=str(bare_repo),
        ),
    )

    try:
        client = TestClient(app)
        response = client.post(
            "/reviews",
            json={"github_url": "https://github.com/acme/demo"},
        )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    data = response.json()
    assert data["summary"]["readme_present"] is False
    assert data["summary"]["total_files"] == 2
    assert list(temp_base.iterdir()) == []


@pytest.mark.parametrize(
    "submitted_url",
    [
        "github.com/acme/demo",
        "git@github.com:acme/demo.git",
        "ssh://git@github.com/acme/demo.git",
    ],
)
def test_post_reviews_accepts_schemeless_and_ssh_urls(
    submitted_url: str,
    tmp_path: Path,
    temp_base: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bare_repo = _create_bare_sample_repo(tmp_path, default_branch="main")

    app.dependency_overrides[get_settings] = lambda: Settings(
        temp_dir_base=str(temp_base),
        max_file_size_bytes=512,
    )
    monkeypatch.setattr(
        "app.routers.reviews.parse_github_url",
        lambda _url: ParsedGitHubUrl(
            owner="acme",
            name="demo",
            canonical_url="https://github.com/acme/demo",
            clone_url=str(bare_repo),
        ),
    )

    try:
        client = TestClient(app)
        response = client.post("/reviews", json={"github_url": submitted_url})
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    assert response.json()["repository"]["url"] == "https://github.com/acme/demo"
    assert list(temp_base.iterdir()) == []


def test_post_reviews_supports_master_default_branch(
    tmp_path: Path,
    temp_base: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bare_repo = _create_bare_sample_repo(tmp_path, default_branch="master")

    app.dependency_overrides[get_settings] = lambda: Settings(
        temp_dir_base=str(temp_base),
        git_max_commits=1,
    )
    monkeypatch.setattr(
        "app.routers.reviews.parse_github_url",
        lambda _url: ParsedGitHubUrl(
            owner="acme",
            name="legacy",
            canonical_url="https://github.com/acme/legacy",
            clone_url=str(bare_repo),
        ),
    )

    try:
        client = TestClient(app)
        response = client.post(
            "/reviews",
            json={"github_url": "https://github.com/acme/legacy"},
        )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    data = response.json()
    assert data["repository"]["branch"] == "master"
    assert data["summary"]["total_commits"] == 2
    assert list(temp_base.iterdir()) == []


def test_post_reviews_cleans_up_temp_dir_on_missing_repo_error(
    tmp_path: Path,
    temp_base: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    missing_repo = tmp_path / "does-not-exist.git"

    app.dependency_overrides[get_settings] = lambda: Settings(
        temp_dir_base=str(temp_base),
    )
    monkeypatch.setattr(
        "app.routers.reviews.parse_github_url",
        lambda _url: ParsedGitHubUrl(
            owner="acme",
            name="missing",
            canonical_url="https://github.com/acme/missing",
            clone_url=str(missing_repo),
        ),
    )

    try:
        client = TestClient(app)
        response = client.post(
            "/reviews",
            json={"github_url": "https://github.com/acme/missing"},
        )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 404
    assert list(temp_base.iterdir()) == []


def test_post_reviews_maps_timeout_and_clone_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _raise_timeout(*_args, **_kwargs):
        raise GitTimeoutError("timed out")

    monkeypatch.setattr("app.routers.reviews.temporary_clone", _raise_timeout)
    client = TestClient(app)
    resp_timeout = client.post(
        "/reviews",
        json={"github_url": "https://github.com/octocat/Hello-World"},
    )
    assert resp_timeout.status_code == 504

    def _raise_clone_error(*_args, **_kwargs):
        raise GitCloneError("network error")

    monkeypatch.setattr("app.routers.reviews.temporary_clone", _raise_clone_error)
    resp_error = client.post(
        "/reviews",
        json={"github_url": "https://github.com/octocat/Hello-World"},
    )
    assert resp_error.status_code == 502
