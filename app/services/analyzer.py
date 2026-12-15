"""Repository traversal, exclusion filtering, language stats, and README extraction."""

from dataclasses import dataclass
import os
from pathlib import Path

from app.config import Settings
from app.schemas import ExclusionSummary, FileEntry, LanguageStat

VCS_METADATA_DIRS = frozenset({".git", ".hg", ".svn"})

EXCLUDED_DIRS = frozenset(
    {
        ".idea",
        ".vscode",
        "node_modules",
        ".venv",
        "venv",
        "env",
        "vendor",
        "Pods",
        "bower_components",
        "jspm_packages",
        ".bundle",
        "site-packages",
        ".yarn",
        ".pnpm-store",
        ".gradle",
        ".cargo",
        "dist",
        "build",
        "out",
        "target",
        ".next",
        ".nuxt",
        ".svelte-kit",
        ".output",
        ".vercel",
        ".cloudflare",
        ".wrangler",
        ".turbo",
        ".cache",
        ".parcel-cache",
        "__pycache__",
        ".pytest_cache",
        ".mypy_cache",
        ".ruff_cache",
        ".tox",
        ".nox",
        "coverage",
        "htmlcov",
        "storybook-static",
        "__snapshots__",
    }
)

EXCLUDED_FILENAMES = frozenset(
    {
        "package-lock.json",
        "pnpm-lock.yaml",
        "yarn.lock",
        "bun.lock",
        "bun.lockb",
        "uv.lock",
        "poetry.lock",
        "Pipfile.lock",
        "Cargo.lock",
        "Gemfile.lock",
        "composer.lock",
        "go.sum",
        "flake.lock",
        "pubspec.lock",
        "Podfile.lock",
        "packages.lock.json",
        ".DS_Store",
        "Thumbs.db",
    }
)

GENERATED_SUFFIXES = (
    ".min.js",
    ".min.css",
    ".bundle.js",
    ".chunk.js",
    ".map",
    ".pb.go",
    "_pb2.py",
    ".g.dart",
)

BINARY_EXTENSIONS = frozenset(
    {
        # Images
        ".png",
        ".jpg",
        ".jpeg",
        ".gif",
        ".webp",
        ".ico",
        ".bmp",
        ".tiff",
        ".tif",
        ".psd",
        ".heic",
        ".avif",
        # Video & audio
        ".mp4",
        ".mov",
        ".avi",
        ".mkv",
        ".webm",
        ".mp3",
        ".wav",
        ".flac",
        ".ogg",
        ".m4a",
        # Archives & packages
        ".zip",
        ".tar",
        ".gz",
        ".tgz",
        ".bz2",
        ".xz",
        ".7z",
        ".rar",
        ".jar",
        ".war",
        ".whl",
        ".deb",
        ".rpm",
        ".dmg",
        ".iso",
        # Executables & compiled artifacts
        ".exe",
        ".dll",
        ".so",
        ".dylib",
        ".a",
        ".o",
        ".obj",
        ".pyc",
        ".pyo",
        ".class",
        ".wasm",
        ".bin",
        ".node",
        # Fonts
        ".woff",
        ".woff2",
        ".ttf",
        ".otf",
        ".eot",
        # Documents & databases
        ".pdf",
        ".doc",
        ".docx",
        ".xls",
        ".xlsx",
        ".ppt",
        ".pptx",
        ".sqlite",
        ".sqlite3",
        ".db",
    }
)

README_CANDIDATES = (
    "readme.md",
    "readme.markdown",
    "readme.mdx",
    "readme.rst",
    "readme.txt",
    "readme",
)

LANGUAGE_BY_FILENAME = {
    "Dockerfile": "Dockerfile",
    "Containerfile": "Dockerfile",
    "Makefile": "Makefile",
    "CMakeLists.txt": "CMake",
}

LANGUAGE_BY_EXTENSION = {
    ".py": "Python",
    ".pyi": "Python",
    ".js": "JavaScript",
    ".mjs": "JavaScript",
    ".cjs": "JavaScript",
    ".jsx": "JavaScript",
    ".ts": "TypeScript",
    ".mts": "TypeScript",
    ".cts": "TypeScript",
    ".tsx": "TypeScript",
    ".svelte": "Svelte",
    ".vue": "Vue",
    ".html": "HTML",
    ".htm": "HTML",
    ".css": "CSS",
    ".scss": "SCSS",
    ".sass": "Sass",
    ".less": "Less",
    ".go": "Go",
    ".rs": "Rust",
    ".java": "Java",
    ".kt": "Kotlin",
    ".kts": "Kotlin",
    ".swift": "Swift",
    ".c": "C",
    ".h": "C",
    ".cpp": "C++",
    ".cc": "C++",
    ".cxx": "C++",
    ".hpp": "C++",
    ".cs": "C#",
    ".rb": "Ruby",
    ".php": "PHP",
    ".dart": "Dart",
    ".scala": "Scala",
    ".r": "R",
    ".lua": "Lua",
    ".sh": "Shell",
    ".bash": "Shell",
    ".zsh": "Shell",
    ".sql": "SQL",
    ".json": "JSON",
    ".yaml": "YAML",
    ".yml": "YAML",
    ".toml": "TOML",
    ".xml": "XML",
    ".md": "Markdown",
    ".mdx": "MDX",
    ".prisma": "Prisma",
    ".graphql": "GraphQL",
    ".gql": "GraphQL",
    ".tf": "Terraform",
}

_BINARY_SNIFF_BYTES = 8192

NON_CODE_LANGUAGES = frozenset({"Markdown", "MDX", "JSON", "YAML", "TOML", "XML"})


@dataclass
class ExtractedReadme:
    """Internal extracted root README metadata and content."""

    path: str
    content: str
    size_bytes: int
    truncated: bool


@dataclass
class AnalysisResult:
    """Aggregated repository file, language, README, and exclusion results."""

    file_structure: list[FileEntry]
    total_analyzed_files: int
    total_analyzed_bytes: int
    files_truncated: bool
    languages: list[LanguageStat]
    primary_languages: list[str]
    readme: ExtractedReadme | None
    exclusions: ExclusionSummary


def _is_generated_filename(filename: str) -> bool:
    """Return True if filename matches generated or minified artifact patterns."""
    lowered = filename.lower()
    return lowered.endswith(GENERATED_SUFFIXES) or ".generated." in lowered


def _detect_language(path: Path) -> str | None:
    """Infer programming/markup language from filename or extension."""
    if path.name in LANGUAGE_BY_FILENAME:
        return LANGUAGE_BY_FILENAME[path.name]
    return LANGUAGE_BY_EXTENSION.get(path.suffix.lower())


def _has_null_bytes(path: Path) -> bool:
    """Sniff the leading bytes of a file to detect extensionless binaries."""
    with path.open("rb") as handle:
        chunk = handle.read(_BINARY_SNIFF_BYTES)
    return b"\x00" in chunk


def compute_primary_languages(
    languages: list[LanguageStat],
    min_percentage: float = 5.0,
    max_count: int = 5,
) -> list[str]:
    """Select the primary programming/markup languages for a repository."""
    code_langs = [lang for lang in languages if lang.name not in NON_CODE_LANGUAGES]
    if code_langs:
        total_code_bytes = sum(lang.bytes for lang in code_langs)
        if total_code_bytes > 0:
            selected = [
                lang.name
                for lang in code_langs
                if (lang.bytes / total_code_bytes) * 100 >= min_percentage
            ][:max_count]
            return selected or [code_langs[0].name]
        return [code_langs[0].name]
    if languages:
        return [languages[0].name]
    return []


def _extract_readme(repo_dir: Path, max_readme_bytes: int) -> ExtractedReadme | None:
    """Find and read a root-level non-symlink README file if present."""
    entries_by_lower: dict[str, Path] = {}
    for entry in sorted(repo_dir.iterdir(), key=lambda p: p.name):
        if entry.is_symlink() or not entry.is_file():
            continue
        entries_by_lower.setdefault(entry.name.lower(), entry)

    selected: Path | None = None
    for candidate in README_CANDIDATES:
        if candidate in entries_by_lower:
            selected = entries_by_lower[candidate]
            break

    if selected is None:
        return None

    size_bytes = selected.stat().st_size
    with selected.open("rb") as handle:
        raw = handle.read(max_readme_bytes + 1)

    truncated = len(raw) > max_readme_bytes
    content_bytes = raw[:max_readme_bytes] if truncated else raw
    content = content_bytes.decode("utf-8", errors="replace")

    return ExtractedReadme(
        path=selected.name,
        content=content,
        size_bytes=size_bytes,
        truncated=truncated,
    )


def analyze_repository(repo_dir: Path, settings: Settings) -> AnalysisResult:
    """Walk a cloned repository, apply exclusions, and compute code metrics."""
    readme = _extract_readme(repo_dir, settings.max_readme_bytes)

    file_structure: list[FileEntry] = []
    total_analyzed_bytes = 0
    files_truncated = False
    language_totals: dict[str, tuple[int, int]] = {}

    excluded_directories = 0
    excluded_files = 0
    excluded_binaries = 0
    excluded_large_files = 0
    excluded_symlinks = 0

    for dirpath, dirnames, filenames in os.walk(repo_dir, topdown=True, followlinks=False):
        current_dir = Path(dirpath)
        dirnames.sort()
        filenames.sort()

        kept_dirs: list[str] = []
        for dirname in dirnames:
            dir_path = current_dir / dirname
            if dir_path.is_symlink():
                excluded_symlinks += 1
                continue
            if dirname in VCS_METADATA_DIRS:
                continue
            if dirname in EXCLUDED_DIRS or dirname.endswith(".egg-info"):
                excluded_directories += 1
                continue
            kept_dirs.append(dirname)
        dirnames[:] = kept_dirs

        for filename in filenames:
            file_path = current_dir / filename
            if file_path.is_symlink():
                excluded_symlinks += 1
                continue
            if not file_path.is_file():
                continue

            if filename in EXCLUDED_FILENAMES or _is_generated_filename(filename):
                excluded_files += 1
                continue

            if file_path.suffix.lower() in BINARY_EXTENSIONS:
                excluded_binaries += 1
                continue

            size_bytes = file_path.stat().st_size
            if size_bytes > settings.max_file_size_bytes:
                excluded_large_files += 1
                continue

            if _has_null_bytes(file_path):
                excluded_binaries += 1
                continue

            if len(file_structure) >= settings.max_analyzed_files:
                files_truncated = True
                continue

            rel_path = file_path.relative_to(repo_dir).as_posix()
            language = _detect_language(file_path)

            file_structure.append(
                FileEntry(
                    path=rel_path,
                    size_bytes=size_bytes,
                    language=language,
                )
            )
            total_analyzed_bytes += size_bytes

            if language is not None:
                prev_files, prev_bytes = language_totals.get(language, (0, 0))
                language_totals[language] = (prev_files + 1, prev_bytes + size_bytes)

    total_lang_bytes = sum(byte_count for _, byte_count in language_totals.values())
    languages = [
        LanguageStat(
            name=lang,
            files=file_count,
            bytes=byte_count,
            percentage=(
                round((byte_count / total_lang_bytes) * 100, 2)
                if total_lang_bytes > 0
                else 0.0
            ),
        )
        for lang, (file_count, byte_count) in sorted(
            language_totals.items(),
            key=lambda item: (-item[1][1], item[0]),
        )
    ]

    return AnalysisResult(
        file_structure=file_structure,
        total_analyzed_files=len(file_structure),
        total_analyzed_bytes=total_analyzed_bytes,
        files_truncated=files_truncated,
        languages=languages,
        primary_languages=compute_primary_languages(languages),
        readme=readme,
        exclusions=ExclusionSummary(
            excluded_directories=excluded_directories,
            excluded_files=excluded_files,
            excluded_binaries=excluded_binaries,
            excluded_large_files=excluded_large_files,
            excluded_symlinks=excluded_symlinks,
        ),
    )
