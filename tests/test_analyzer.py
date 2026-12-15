"""Unit tests for repository analysis, exclusions, language stats, and README extraction."""

from pathlib import Path

from app.config import Settings
from app.services.analyzer import analyze_repository


def test_analyzer_extracts_code_and_excludes_noise(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    (repo / ".git" / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")

    # Analyzed source files
    (repo / "src").mkdir()
    (repo / "src" / "main.py").write_text("print('hello')\n", encoding="utf-8")
    (repo / "src" / "app.ts").write_text("export const x = 1;\n", encoding="utf-8")
    (repo / "Dockerfile").write_text("FROM python:3.10\n", encoding="utf-8")
    (repo / "readme.MD").write_text("# Sample Project\n\nDetails here.\n", encoding="utf-8")

    # Excluded directories
    (repo / "node_modules" / "pkg").mkdir(parents=True)
    (repo / "node_modules" / "pkg" / "index.js").write_text("module.exports = {};\n", encoding="utf-8")
    (repo / ".venv" / "lib").mkdir(parents=True)
    (repo / ".venv" / "lib" / "site.py").write_text("x = 1\n", encoding="utf-8")
    (repo / "dist").mkdir()
    (repo / "dist" / "out.js").write_text("console.log(1);\n", encoding="utf-8")
    (repo / "__pycache__").mkdir()
    (repo / "__pycache__" / "main.cpython-310.pyc").write_bytes(b"\x00\x01\x02")
    (repo / "demo.egg-info").mkdir()
    (repo / "demo.egg-info" / "PKG-INFO").write_text("Name: demo\n", encoding="utf-8")

    # Excluded lockfiles & generated files
    (repo / "package-lock.json").write_text("{}", encoding="utf-8")
    (repo / "uv.lock").write_text("version = 1\n", encoding="utf-8")
    (repo / "src" / "bundle.min.js").write_text("var a=1;", encoding="utf-8")
    (repo / "src" / "types.generated.ts").write_text("export type T = string;", encoding="utf-8")

    # Excluded binaries (known extension + null-byte sniffing)
    (repo / "logo.png").write_bytes(b"\x89PNG\r\n\x1a\n")
    (repo / "extensionless_bin").write_bytes(b"\x7fELF\x00\x01\x02")

    # Excluded large file
    (repo / "src" / "huge.py").write_text("x = 'a'\n" * 100, encoding="utf-8")

    # Excluded symlinks (pointing outside the repository)
    outside_secret = tmp_path / "secret.txt"
    outside_secret.write_text("TOP SECRET", encoding="utf-8")
    (repo / "leak.py").symlink_to(outside_secret)
    outside_dir = tmp_path / "outside_dir"
    outside_dir.mkdir()
    (outside_dir / "hidden.py").write_text("print('escaped')", encoding="utf-8")
    (repo / "linked_dir").symlink_to(outside_dir)

    settings = Settings(max_file_size_bytes=200, max_readme_bytes=1024)
    result = analyze_repository(repo, settings)

    analyzed_paths = [entry.path for entry in result.file_structure]
    assert analyzed_paths == [
        "Dockerfile",
        "readme.MD",
        "src/app.ts",
        "src/main.py",
    ]
    assert result.total_analyzed_files == 4
    assert result.files_truncated is False

    assert result.readme is not None
    assert result.readme.path == "readme.MD"
    assert result.readme.content.startswith("# Sample Project")
    assert result.readme.truncated is False

    lang_names = [lang.name for lang in result.languages]
    assert set(lang_names) == {"Dockerfile", "Markdown", "Python", "TypeScript"}
    assert round(sum(lang.percentage for lang in result.languages), 1) == 100.0
    assert "Markdown" not in result.primary_languages
    assert set(result.primary_languages) == {"TypeScript", "Dockerfile", "Python"}

    assert result.exclusions.excluded_directories == 5
    assert result.exclusions.excluded_files == 4
    assert result.exclusions.excluded_binaries == 2
    assert result.exclusions.excluded_large_files == 1
    assert result.exclusions.excluded_symlinks == 2


def test_analyzer_truncates_readme_and_ignores_symlinked_readme(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()

    outside = tmp_path / "outside_readme.md"
    outside.write_text("SHOULD NOT BE READ", encoding="utf-8")
    (repo / "README.md").symlink_to(outside)

    settings = Settings(max_readme_bytes=10)
    res_symlink_only = analyze_repository(repo, settings)
    assert res_symlink_only.readme is None
    assert res_symlink_only.exclusions.excluded_symlinks == 1

    (repo / "README.md").unlink()
    (repo / "README.txt").write_text("0123456789ABCDEF", encoding="utf-8")
    res_truncated = analyze_repository(repo, settings)
    assert res_truncated.readme is not None
    assert res_truncated.readme.path == "README.txt"
    assert res_truncated.readme.content == "0123456789"
    assert res_truncated.readme.size_bytes == 16
    assert res_truncated.readme.truncated is True


def test_analyzer_respects_max_analyzed_files(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    for idx in range(5):
        (repo / f"file_{idx}.py").write_text(f"x = {idx}\n", encoding="utf-8")

    result = analyze_repository(repo, Settings(max_analyzed_files=3))
    assert result.total_analyzed_files == 3
    assert result.files_truncated is True


def test_analyzer_primary_languages_falls_back_when_only_docs(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "README.md").write_text("# Docs Only\n", encoding="utf-8")

    result = analyze_repository(repo, Settings())
    assert result.primary_languages == ["Markdown"]
