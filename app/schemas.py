"""Pydantic request and response schemas for repository review endpoints."""

from pydantic import BaseModel, field_validator

from app.services.github_url import parse_github_url


class ReviewCreateRequest(BaseModel):
    """Request payload for creating a repository review snapshot."""

    github_url: str

    @field_validator("github_url")
    @classmethod
    def validate_github_url(cls, value: str) -> str:
        """Validate and normalize the submitted GitHub repository URL."""
        return parse_github_url(value).canonical_url


class FileEntry(BaseModel):
    """Internal analyzed repository file entry."""

    path: str
    size_bytes: int
    language: str | None


class LanguageStat(BaseModel):
    """Internal aggregated language statistics across analyzed files."""

    name: str
    files: int
    bytes: int
    percentage: float


class CommitEntry(BaseModel):
    """Internal commit metadata and line-level diff size for a single commit."""

    sha: str
    short_sha: str
    author_name: str
    author_email: str
    authored_at: str
    subject: str
    body: str
    files_changed: int
    insertions: int
    deletions: int


class CommitSummary(BaseModel):
    """Internal aggregate commit statistics across the default branch history."""

    total_commits: int
    first_commit_at: str | None
    last_commit_at: str | None
    unique_authors: int
    commits_truncated: bool


class ExclusionSummary(BaseModel):
    """Internal counts of items excluded from code analysis."""

    excluded_directories: int
    excluded_files: int
    excluded_binaries: int
    excluded_large_files: int
    excluded_symlinks: int


class RepositoryInfo(BaseModel):
    """Metadata identifying the cloned repository and snapshot commit."""

    url: str
    branch: str | None
    head_commit: str | None


class ReviewSummary(BaseModel):
    """Summary-only metrics for Milestone 1 repository ingestion."""

    total_files: int
    primary_languages: list[str]
    total_commits: int
    unique_authors: int
    readme_present: bool


class ReviewResponse(BaseModel):
    """Milestone 1 summary-only response payload for POST /reviews."""

    review_id: str
    repository: RepositoryInfo
    summary: ReviewSummary
