"""Validation and normalization for GitHub repository URLs."""

from dataclasses import dataclass
import re
from urllib.parse import urlsplit

_ALLOWED_HTTPS_HOSTS = {"github.com", "www.github.com"}
_OWNER_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})$")
_REPO_RE = re.compile(r"^[A-Za-z0-9._-]{1,100}$")


@dataclass(frozen=True)
class ParsedGitHubUrl:
    """Normalized GitHub repository coordinates and URLs."""

    owner: str
    name: str
    canonical_url: str
    clone_url: str


def _extract_owner_and_repo(path: str) -> tuple[str, str]:
    """Split a repository path into validated (owner, repo) components."""
    trimmed = path.strip("/")
    parts = trimmed.split("/") if trimmed else []
    if len(parts) != 2:
        raise ValueError(
            "GitHub URL must point directly to a repository (github.com/<owner>/<repo>)."
        )

    owner, repo_part = parts
    repo = repo_part[:-4] if repo_part.endswith(".git") else repo_part

    if not _OWNER_RE.fullmatch(owner):
        raise ValueError("Invalid GitHub repository owner name.")

    if not _REPO_RE.fullmatch(repo) or repo in {".", ".."}:
        raise ValueError("Invalid GitHub repository name.")

    return owner, repo


def parse_github_url(raw_url: str) -> ParsedGitHubUrl:
    """Validate and normalize HTTPS, scheme-less, and SSH GitHub repository URLs."""
    if not isinstance(raw_url, str):
        raise ValueError("GitHub URL must be a string.")

    cleaned = raw_url.strip()
    if not cleaned:
        raise ValueError("GitHub URL cannot be empty.")

    lowered = cleaned.lower()

    if lowered.startswith("git@github.com:"):
        raw_path = cleaned[len("git@github.com:") :]
        if "?" in raw_path or "#" in raw_path or raw_path.startswith("/"):
            raise ValueError("Invalid SSH GitHub repository URL.")
        owner, repo = _extract_owner_and_repo(raw_path.rstrip("/"))
    elif lowered.startswith("ssh://"):
        try:
            parsed = urlsplit(cleaned)
        except ValueError as exc:
            raise ValueError("Invalid SSH GitHub repository URL.") from exc

        if (
            parsed.scheme.lower() != "ssh"
            or (parsed.hostname or "").lower() != "github.com"
            or parsed.username != "git"
            or parsed.password is not None
            or parsed.port is not None
            or ":" in parsed.netloc
            or parsed.query
            or parsed.fragment
        ):
            raise ValueError(
                "Only ssh://git@github.com/<owner>/<repo> URLs are supported."
            )
        owner, repo = _extract_owner_and_repo(parsed.path)
    else:
        if "://" not in cleaned and lowered.startswith(
            ("github.com/", "www.github.com/")
        ):
            cleaned = f"https://{cleaned}"

        try:
            parsed = urlsplit(cleaned)
        except ValueError as exc:
            raise ValueError("Invalid GitHub repository URL.") from exc

        if parsed.scheme.lower() != "https":
            raise ValueError(
                "Only https://, scheme-less github.com/, or git@github.com SSH repository URLs are supported."
            )

        if (
            parsed.username is not None
            or parsed.password is not None
            or "@" in parsed.netloc
            or parsed.port is not None
            or ":" in parsed.netloc
        ):
            raise ValueError(
                "GitHub URL must not include credentials or a custom port."
            )

        if parsed.query or parsed.fragment:
            raise ValueError(
                "GitHub URL must not include query parameters or fragments."
            )

        if (parsed.hostname or "").lower() not in _ALLOWED_HTTPS_HOSTS:
            raise ValueError("URL host must be github.com.")

        owner, repo = _extract_owner_and_repo(parsed.path)

    return ParsedGitHubUrl(
        owner=owner,
        name=repo,
        canonical_url=f"https://github.com/{owner}/{repo}",
        clone_url=f"https://github.com/{owner}/{repo}.git",
    )
