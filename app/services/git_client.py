"""Safe Git cloning, metadata extraction, and temporary directory cleanup."""

from contextlib import contextmanager
from dataclasses import dataclass
import os
from pathlib import Path
import shutil
import stat
import subprocess
import tempfile
from typing import Callable, Iterator

from app.config import Settings
from app.schemas import CommitEntry, CommitSummary


class GitCloneError(Exception):
    """Raised when cloning or inspecting a Git repository fails."""


class RepositoryNotFoundError(GitCloneError):
    """Raised when the remote repository does not exist or requires auth."""


class GitTimeoutError(GitCloneError):
    """Raised when a Git clone operation exceeds the configured timeout."""


@dataclass
class GitMetadata:
    """Extracted Git branch, HEAD commit, and commit history metrics."""

    default_branch: str | None
    head_commit: str | None
    commit_summary: CommitSummary
    commit_history: list[CommitEntry]


def _handle_remove_readonly(
    func: Callable[[str], None],
    path: str,
    _exc_info: object,
) -> None:
    """Ensure read-only Git pack/object files can be removed during cleanup."""
    try:
        mode = stat.S_IRWXU if os.path.isdir(path) else (stat.S_IRUSR | stat.S_IWUSR)
        os.chmod(path, mode)
    except OSError:
        pass
    func(path)


def _git_env() -> dict[str, str]:
    """Return environment variables that disable interactive Git prompts."""
    env = os.environ.copy()
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["GIT_ASKPASS"] = ""
    return env


def _run_git(
    repo_dir: Path,
    args: list[str],
    timeout_seconds: int | None = None,
) -> subprocess.CompletedProcess[str]:
    """Execute a Git command inside an already cloned repository."""
    return subprocess.run(
        ["git", "-C", str(repo_dir), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=_git_env(),
        timeout=timeout_seconds,
        check=False,
    )


def _classify_clone_failure(stderr: str) -> GitCloneError:
    """Map Git stderr output to a domain-specific clone error."""
    lowered = stderr.lower()
    not_found_markers = (
        "repository not found",
        "authentication failed",
        "could not read username",
        "access denied",
        "does not appear to be a git repository",
        "does not exist",
    )
    if any(marker in lowered for marker in not_found_markers):
        return RepositoryNotFoundError(
            "Repository was not found or is not publicly accessible."
        )
    message = stderr.strip() or "Git clone failed."
    return GitCloneError(f"Failed to clone repository: {message}")


@contextmanager
def temporary_clone(clone_url: str, settings: Settings) -> Iterator[Path]:
    """Clone a repository's default branch into a temp dir and always clean up."""
    if settings.temp_dir_base is not None:
        Path(settings.temp_dir_base).mkdir(parents=True, exist_ok=True)

    tmp_root = Path(
        tempfile.mkdtemp(prefix="repo-review-", dir=settings.temp_dir_base)
    )
    repo_dir = tmp_root / "repo"

    cmd = [
        "git",
        "-c",
        "core.symlinks=false",
        "-c",
        "core.hooksPath=/dev/null",
        "clone",
        "--single-branch",
        "--",
        clone_url,
        str(repo_dir),
    ]

    try:
        try:
            result = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                env=_git_env(),
                timeout=settings.git_clone_timeout_seconds,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise GitTimeoutError(
                f"Repository clone timed out after {settings.git_clone_timeout_seconds}s."
            ) from exc

        if result.returncode != 0:
            raise _classify_clone_failure(result.stderr)

        yield repo_dir
    finally:
        shutil.rmtree(tmp_root, onerror=_handle_remove_readonly)


def _extract_commit_summary(repo_dir: Path, max_commits: int) -> CommitSummary:
    """Compute aggregate commit statistics across the full default branch history."""
    result = _run_git(repo_dir, ["log", "--format=%aI%x1f%ae%x1f%an%x1e"])
    if result.returncode != 0:
        raise GitCloneError(
            f"Failed to read commit summary: {result.stderr.strip() or 'git log failed'}"
        )

    records: list[tuple[str, str, str]] = []
    for raw_record in result.stdout.split("\x1e"):
        cleaned = raw_record.strip("\r\n")
        if not cleaned:
            continue
        parts = cleaned.split("\x1f", 2)
        if len(parts) != 3:
            continue
        records.append((parts[0].strip(), parts[1].strip(), parts[2].strip()))

    if not records:
        return CommitSummary(
            total_commits=0,
            first_commit_at=None,
            last_commit_at=None,
            unique_authors=0,
            commits_truncated=False,
        )

    authors = {
        (email.lower() if email else name.lower())
        for _, email, name in records
        if email or name
    }

    total_commits = len(records)
    return CommitSummary(
        total_commits=total_commits,
        first_commit_at=records[-1][0] or None,
        last_commit_at=records[0][0] or None,
        unique_authors=len(authors),
        commits_truncated=total_commits > max_commits,
    )


def _parse_numstat(numstat_block: str) -> tuple[int, int, int]:
    """Parse git log --numstat output into (files_changed, insertions, deletions)."""
    files_changed = 0
    insertions = 0
    deletions = 0

    for line in numstat_block.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        parts = stripped.split("\t", 2)
        if len(parts) < 3:
            continue
        files_changed += 1
        added_raw, deleted_raw = parts[0], parts[1]
        if added_raw != "-" and deleted_raw != "-":
            try:
                insertions += int(added_raw)
                deletions += int(deleted_raw)
            except ValueError:
                continue

    return files_changed, insertions, deletions


def _extract_commit_history(repo_dir: Path, max_commits: int) -> list[CommitEntry]:
    """Extract per-commit metadata, messages, and diff sizes up to max_commits."""
    if max_commits <= 0:
        return []

    result = _run_git(
        repo_dir,
        [
            "log",
            "-n",
            str(max_commits),
            "--numstat",
            "--format=%x1e%H%x1f%h%x1f%an%x1f%ae%x1f%aI%x1f%s%x1f%b%x1f",
        ],
    )
    if result.returncode != 0:
        raise GitCloneError(
            f"Failed to read commit history: {result.stderr.strip() or 'git log failed'}"
        )

    commits: list[CommitEntry] = []
    for raw_chunk in result.stdout.split("\x1e"):
        if not raw_chunk.strip():
            continue
        parts = raw_chunk.split("\x1f", 7)
        if len(parts) < 8:
            continue

        sha, short_sha, author_name, author_email, authored_at, subject, body, numstat = parts
        files_changed, insertions, deletions = _parse_numstat(numstat)

        commits.append(
            CommitEntry(
                sha=sha.strip(),
                short_sha=short_sha.strip(),
                author_name=author_name.strip(),
                author_email=author_email.strip(),
                authored_at=authored_at.strip(),
                subject=subject.strip(),
                body=body.replace("\r\n", "\n").strip(),
                files_changed=files_changed,
                insertions=insertions,
                deletions=deletions,
            )
        )

    return commits


def extract_git_metadata(repo_dir: Path, max_commits: int) -> GitMetadata:
    """Extract default branch, HEAD SHA, commit summary, and commit history."""
    head_check = _run_git(repo_dir, ["rev-parse", "--verify", "HEAD"])
    if head_check.returncode != 0:
        branch_res = _run_git(repo_dir, ["symbolic-ref", "--short", "HEAD"])
        default_branch = (
            branch_res.stdout.strip()
            if branch_res.returncode == 0 and branch_res.stdout.strip()
            else None
        )
        return GitMetadata(
            default_branch=default_branch,
            head_commit=None,
            commit_summary=CommitSummary(
                total_commits=0,
                first_commit_at=None,
                last_commit_at=None,
                unique_authors=0,
                commits_truncated=False,
            ),
            commit_history=[],
        )

    head_commit = head_check.stdout.strip() or None

    branch_res = _run_git(repo_dir, ["rev-parse", "--abbrev-ref", "HEAD"])
    raw_branch = branch_res.stdout.strip() if branch_res.returncode == 0 else ""
    default_branch = raw_branch if raw_branch and raw_branch != "HEAD" else None

    commit_summary = _extract_commit_summary(repo_dir, max_commits)
    commit_history = _extract_commit_history(repo_dir, max_commits)

    return GitMetadata(
        default_branch=default_branch,
        head_commit=head_commit,
        commit_summary=commit_summary,
        commit_history=commit_history,
    )
