import json
import os
from collections import Counter, defaultdict
from pathlib import Path

PROFILE_DIR = Path("repo_profiles")

SKIP_DIRS = {
    ".git", "node_modules", "venv", ".venv", "__pycache__",
    "dist", "build", ".next", "target", "vendor",
}

MAX_LISTED_FILES = 3000
MANIFEST_MAX_CHARS = 4000

LANGUAGE_BY_SUFFIX = {
    ".py": "Python", ".js": "JavaScript", ".jsx": "JavaScript",
    ".ts": "TypeScript", ".tsx": "TypeScript",
    ".java": "Java", ".kt": "Kotlin", ".kts": "Kotlin", ".swift": "Swift",
    ".cs": "C#", ".go": "Go", ".rs": "Rust", ".php": "PHP", ".rb": "Ruby",
    ".c": "C", ".h": "C", ".cpp": "C++", ".hpp": "C++", ".cc": "C++",
    ".dart": "Dart", ".scala": "Scala", ".vue": "Vue", ".svelte": "Svelte",
    ".scss": "SCSS", ".css": "CSS", ".html": "HTML",
    ".sh": "Shell", ".bash": "Shell", ".sql": "SQL",
    ".xml": "XML", ".md": "Markdown", ".rst": "reStructuredText",
    ".txt": "Text", ".json": "JSON", ".yaml": "YAML", ".yml": "YAML",
    ".toml": "TOML", ".ini": "INI", ".cfg": "INI",
}

LANGUAGE_BY_FILENAME = {"dockerfile": "Dockerfile", "makefile": "Makefile"}

# Listed in the profile but not ranked as "code" in the percentages.
NON_CODE_LANGUAGES = {
    "Markdown", "JSON", "YAML", "TOML", "XML",
    "reStructuredText", "Text", "INI",
}

ENTRY_NAMES = {
    "main.py", "app.py", "manage.py", "wsgi.py", "asgi.py", "application.py",
    "main.js", "index.js", "server.js", "app.js",
    "main.ts", "index.ts", "server.ts", "app.ts",
    "main.go", "main.rs", "main.java", "main.kt", "main.dart",
    "program.cs", "index.php", "pubspec.yaml",
}

MANIFEST_NAMES = {
    "package.json", "requirements.txt", "pyproject.toml", "pom.xml",
    "go.mod", "cargo.toml", "dockerfile", "docker-compose.yml",
    "docker-compose.yaml", ".env.example", "setup.py", "build.gradle",
    "gemfile", "composer.json", "makefile",
}


def _language_for(path: Path) -> str | None:
    return (
        LANGUAGE_BY_FILENAME.get(path.name.lower())
        or LANGUAGE_BY_SUFFIX.get(path.suffix.lower())
    )


MAX_COUNT_BYTES = 3_000_000


def _count_lines(path: Path) -> int:
    """Stream-count lines; very large files are estimated from their size."""
    try:
        size = path.stat().st_size
        if size > MAX_COUNT_BYTES:
            return size // 40  # ~40 bytes per line
        with path.open("rb") as handle:
            return sum(chunk.count(b"\n") for chunk in iter(lambda: handle.read(1 << 20), b""))
    except OSError:
        return 0


def _read_head(path: Path, limit: int) -> str:
    try:
        with path.open("r", encoding="utf-8", errors="ignore") as handle:
            return handle.read(limit)
    except OSError:
        return ""


def build_repo_profile(repository_path: str) -> dict:
    """Scan every file in a repository and return confirmed facts."""
    root = Path(repository_path)
    files: list[str] = []
    total_files = 0
    folders: list[str] = []
    language_stats: dict[str, dict[str, int]] = defaultdict(lambda: {"files": 0, "lines": 0})
    top_dirs: Counter[str] = Counter()
    entry_points: list[str] = []
    manifests: dict[str, str] = {}

    root = root.resolve()

    for current, dirs, filenames in os.walk(root):
        # Prune ignored directories so node_modules/.git are never traversed.
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
        current_path = Path(current)
        rel_dir = current_path.relative_to(root).parts

        for directory in dirs:
            folders.append("/".join((*rel_dir, directory)))

        for filename in filenames:
            path = current_path / filename
            rel_parts = (*rel_dir, filename)
            rel = "/".join(rel_parts)

            total_files += 1
            if len(files) < MAX_LISTED_FILES:
                files.append(rel)

            if len(rel_parts) > 1:
                top_dirs[rel_parts[0]] += 1

            language = _language_for(path)
            lower_name = filename.lower()
            is_manifest = lower_name in MANIFEST_NAMES or lower_name.startswith("readme")

            if language:
                language_stats[language]["files"] += 1
                language_stats[language]["lines"] += _count_lines(path)

            if lower_name in ENTRY_NAMES:
                entry_points.append(rel)

            if is_manifest:
                manifests[rel] = _read_head(path, MANIFEST_MAX_CHARS)

    code_lines = sum(
        stats["lines"]
        for language, stats in language_stats.items()
        if language not in NON_CODE_LANGUAGES
    )

    languages = []
    for language, stats in language_stats.items():
        counted = language not in NON_CODE_LANGUAGES
        percent = (stats["lines"] / code_lines * 100) if counted and code_lines else 0.0
        languages.append({
            "language": language,
            "files": stats["files"],
            "lines": stats["lines"],
            "percent": round(percent, 2),
        })
    languages.sort(key=lambda item: (item["percent"] == 0, -item["lines"], item["language"]))

    return {
        "repository_id": root.name,
        "total_files": total_files,
        "total_folders": len(folders),
        "folders": sorted(folders)[:MAX_LISTED_FILES],
        "total_code_lines": code_lines,
        "languages": languages,
        "top_directories": dict(top_dirs.most_common(30)),
        "entry_points": sorted(set(entry_points)),
        "manifests": manifests,
        "files": sorted(files),
        "files_truncated": total_files > len(files),
        "has_readme": any(
            Path(name).name.lower().startswith("readme") for name in manifests
        ),
    }


def save_profile(repository_id: str, profile: dict) -> Path:
    """Persist a profile as JSON keyed by repository id."""
    PROFILE_DIR.mkdir(parents=True, exist_ok=True)
    path = PROFILE_DIR / f"{repository_id}.json"
    path.write_text(json.dumps(profile, indent=2), encoding="utf-8")
    return path


def load_profile(repository_id: str) -> dict | None:
    """Load a saved profile, or None if missing or unreadable."""
    path = PROFILE_DIR / f"{repository_id}.json"
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def profile_to_text(profile: dict | None, detailed: bool = False) -> str:
    """Render a profile as a prompt block. ``detailed`` adds file list and manifests."""
    if not profile:
        return (
            "REPOSITORY PROFILE: unavailable. The repository has not been "
            "indexed yet, so language and structure facts cannot be confirmed."
        )

    lines = ["REPOSITORY PROFILE (computed by scanning every file, not guessed)"]
    lines.append(f"Total files: {profile.get('total_files', 0)}")
    if "total_folders" in profile:
        lines.append(f"Total folders (excluding .git, node_modules, venv, build output): {profile['total_folders']}")

    languages = profile.get("languages", [])
    if languages:
        lines.append(
            "Languages: " + ", ".join(
                f"{item['language']} ({item['files']} files, {item['lines']} lines"
                + (f", {item['percent']}% of code)" if item["percent"] else ")")
                for item in languages
            )
        )
        lines.append(f"Total lines of code (excluding docs/config): {profile.get('total_code_lines', 0)}")

    if profile.get("top_directories"):
        lines.append("Top directories: " + ", ".join(
            f"{name} ({count} files)" for name, count in profile["top_directories"].items()
        ))

    if profile.get("entry_points"):
        lines.append("Entry points: " + ", ".join(profile["entry_points"][:50]))

    if "has_readme" in profile and not profile["has_readme"]:
        lines.append(
            "README: none in this repository. Infer the project's purpose from "
            "entry points, dependencies, folder names and the code itself."
        )

    if profile.get("manifests"):
        lines.append("Manifests/docs found: " + ", ".join(list(profile["manifests"])[:50]))

    if detailed:
        all_files = profile.get("files", [])
        shown = all_files[:500]
        note = " (list truncated)" if len(all_files) > len(shown) or profile.get("files_truncated") else ""
        if profile.get("folders"):
            lines.append("Folders:")
            lines.extend(profile["folders"][:300])
        lines.append(f"Files{note}:")
        lines.extend(shown)
        for path, text in list(profile.get("manifests", {}).items())[:8]:
            lines.append(f"--- {path} ---\n{text[:1500]}")

    return "\n".join(lines)


def ensure_profile(repository_id: str) -> dict | None:
    """Load the saved profile, building it from the clone if missing or outdated."""
    profile = load_profile(repository_id)
    if profile is not None and "total_folders" in profile:
        return profile

    try:
        from app.services.repository_service import get_repository_path

        profile = build_repo_profile(get_repository_path(repository_id))
        profile["repository_id"] = repository_id
        save_profile(repository_id, profile)
        return profile
    except Exception:
        return profile
