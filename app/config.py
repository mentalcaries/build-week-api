"""Application settings loaded from environment variables."""

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime configuration for repository cloning and analysis."""

    model_config = SettingsConfigDict(env_prefix="REVIEW_API_")

    git_clone_timeout_seconds: int = 60
    git_max_commits: int = 200
    max_file_size_bytes: int = 512 * 1024
    max_readme_bytes: int = 100 * 1024
    max_analyzed_files: int = 5000
    temp_dir_base: str | None = None


def get_settings() -> Settings:
    """Return application settings for FastAPI dependency injection."""
    return Settings()
