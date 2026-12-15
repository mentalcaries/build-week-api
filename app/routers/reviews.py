"""Router for POST /reviews repository cloning and analysis."""

from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException

from app.config import Settings, get_settings
from app.schemas import (
    RepositoryInfo,
    ReviewCreateRequest,
    ReviewResponse,
    ReviewSummary,
)
from app.services.analyzer import analyze_repository
from app.services.git_client import (
    GitCloneError,
    GitTimeoutError,
    RepositoryNotFoundError,
    extract_git_metadata,
    temporary_clone,
)
from app.services.github_url import parse_github_url

router = APIRouter(prefix="/reviews", tags=["reviews"])


@router.post("", response_model=ReviewResponse)
def create_review(
    payload: ReviewCreateRequest,
    settings: Settings = Depends(get_settings),
) -> ReviewResponse:
    """Clone a GitHub repository temporarily, extract summary metrics, and clean up."""
    parsed = parse_github_url(payload.github_url)
    review_id = f"rev_{uuid4().hex[:12]}"

    try:
        with temporary_clone(parsed.clone_url, settings) as repo_dir:
            git_meta = extract_git_metadata(repo_dir, settings.git_max_commits)
            analysis = analyze_repository(repo_dir, settings)
    except RepositoryNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except GitTimeoutError as exc:
        raise HTTPException(status_code=504, detail=str(exc)) from exc
    except GitCloneError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    return ReviewResponse(
        review_id=review_id,
        repository=RepositoryInfo(
            url=parsed.canonical_url,
            branch=git_meta.default_branch,
            head_commit=git_meta.head_commit,
        ),
        summary=ReviewSummary(
            total_files=analysis.total_analyzed_files,
            primary_languages=analysis.primary_languages,
            total_commits=git_meta.commit_summary.total_commits,
            unique_authors=git_meta.commit_summary.unique_authors,
            readme_present=analysis.readme is not None,
        ),
    )
