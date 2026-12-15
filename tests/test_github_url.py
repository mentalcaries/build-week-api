"""Unit tests for GitHub repository URL validation and normalization."""

import pytest

from app.services.github_url import parse_github_url


@pytest.mark.parametrize(
    ("raw_url", "expected_owner", "expected_name"),
    [
        ("https://github.com/octocat/Hello-World", "octocat", "Hello-World"),
        ("https://github.com/octocat/Hello-World.git", "octocat", "Hello-World"),
        ("https://github.com/octocat/Hello-World/", "octocat", "Hello-World"),
        ("https://www.github.com/octocat/Hello-World.git/", "octocat", "Hello-World"),
        ("  https://github.com/my-org/git-client  ", "my-org", "git-client"),
        ("https://github.com/org1/my_repo.v2", "org1", "my_repo.v2"),
        ("github.com/octocat/Hello-World", "octocat", "Hello-World"),
        ("github.com/octocat/Hello-World.git", "octocat", "Hello-World"),
        ("github.com/octocat/Hello-World/", "octocat", "Hello-World"),
        ("www.github.com/octocat/Hello-World", "octocat", "Hello-World"),
        ("git@github.com:octocat/Hello-World.git", "octocat", "Hello-World"),
        ("git@github.com:octocat/Hello-World", "octocat", "Hello-World"),
        ("ssh://git@github.com/octocat/Hello-World.git", "octocat", "Hello-World"),
        ("ssh://git@github.com/octocat/Hello-World", "octocat", "Hello-World"),
    ],
)
def test_parse_valid_github_urls(
    raw_url: str,
    expected_owner: str,
    expected_name: str,
) -> None:
    parsed = parse_github_url(raw_url)
    assert parsed.owner == expected_owner
    assert parsed.name == expected_name
    assert parsed.canonical_url == f"https://github.com/{expected_owner}/{expected_name}"
    assert parsed.clone_url == f"https://github.com/{expected_owner}/{expected_name}.git"


@pytest.mark.parametrize(
    "invalid_url",
    [
        "",
        "   ",
        "http://github.com/octocat/Hello-World",
        "file:///tmp/some-repo",
        "https://gitlab.com/octocat/Hello-World",
        "git@gitlab.com:octocat/Hello-World.git",
        "ssh://alice@github.com/octocat/Hello-World.git",
        "git@github.com:/octocat/Hello-World.git",
        "git@github.com:octocat/Hello-World/extra",
        "https://user:token@github.com/octocat/Hello-World",
        "https://@github.com/octocat/Hello-World",
        "https://github.com:443/octocat/Hello-World",
        "https://github.com/octocat/Hello-World?tab=readme",
        "https://github.com/octocat/Hello-World#readme",
        "https://github.com/octocat/Hello-World/tree/main",
        "github.com/octocat/Hello-World/tree/main",
        "https://github.com/octocat",
        "https://github.com/octocat/.",
        "https://github.com/octocat/..",
        "https://github.com/octocat//Hello-World",
        "--upload-pack=evil",
    ],
)
def test_reject_invalid_github_urls(invalid_url: str) -> None:
    with pytest.raises(ValueError):
        parse_github_url(invalid_url)
