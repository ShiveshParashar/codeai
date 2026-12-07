import os
import re
import uuid
from pathlib import Path
from git import Repo

REPOSITORY_DIR = Path("repositories")

ALLOWED_EXTENSIONS = {
    ".py", ".js", ".jsx", ".ts", ".tsx",
    ".java", ".cpp", ".c", ".h", ".hpp",
    ".go", ".rs", ".php", ".rb",
    ".html", ".css", ".sql",
    ".json", ".yaml", ".yml",
    ".md", ".rst", ".txt", ".toml", ".ini", ".cfg", ".xml",
    ".kt", ".swift", ".cs", ".dart", ".scala", ".vue", ".scss", ".sh",
}

# Files without a useful extension that are still worth indexing.
SPECIAL_FILENAMES = {"Dockerfile", "Makefile", ".env.example"}

# Machine-generated files that only add noise to retrieval.
IGNORED_FILENAMES = {
    "package-lock.json", "yarn.lock", "pnpm-lock.yaml",
    "poetry.lock", "Cargo.lock", "composer.lock",
}

MAX_FILE_SIZE = 500_000


def validate_github_url(url: str):
    pattern = (
        r"^https://github\.com/"
        r"[A-Za-z0-9_.-]+/"
        r"[A-Za-z0-9_.-]+/?$"
    )

    if not re.match(pattern, url):
        raise ValueError("Only valid HTTPS GitHub repository URLs are allowed.")

    return url.rstrip("/")


def clone_repository(github_url: str, branch: str | None = None, access_token: str | None = None):
    github_url = validate_github_url(github_url)

    clone_url = github_url
    if access_token:
        from urllib.parse import quote
        clone_url = github_url.replace("https://github.com/", f"https://{quote(access_token, safe='')}@github.com/", 1)

    repo_id = str(uuid.uuid4())
    destination = (REPOSITORY_DIR / repo_id).resolve()

    REPOSITORY_DIR.mkdir(exist_ok=True)

    try:
        clone_options = {
            "depth": 1,
            "no_checkout": False,
        }
        if branch:
            clone_options["branch"] = branch
        Repo.clone_from(
            clone_url,
            destination,
            **clone_options
        )
    except Exception as exc:
        message = str(exc)
        if access_token:
            message = message.replace(access_token, "[REDACTED]")
        raise ValueError(f"Repository cloning failed: {message}")

    return {
        "repository_id": repo_id,
        "repository_path": str(destination),
        "github_url": github_url
    }


def iter_source_files(repository_path: str):
    """Yield source files one at a time so huge repos never sit fully in memory."""
    root = Path(repository_path).resolve()

    for current_root, dirs, filenames in os.walk(root):

        dirs[:] = [
            d for d in dirs
            if d not in {
                ".git", "node_modules", "venv",
                ".venv", "__pycache__", "dist",
                "build", ".next", "target", "vendor"
            }
        ]

        for filename in filenames:

            file_path = Path(current_root) / filename

            if file_path.name in IGNORED_FILENAMES:
                continue

            if (
                file_path.suffix.lower() not in ALLOWED_EXTENSIONS
                and file_path.name not in SPECIAL_FILENAMES
            ):
                continue

            try:
                if file_path.stat().st_size > MAX_FILE_SIZE:
                    continue

                relative_path = file_path.relative_to(root).as_posix()

                content = file_path.read_text(
                    encoding="utf-8",
                    errors="ignore"
                )

                yield {
                    "path": relative_path,
                    "content": content,
                    "extension": file_path.suffix.lower()
                }

            except (OSError, ValueError):
                continue


def get_source_files(repository_path: str):
    """All source files as a list (use iter_source_files for very large repos)."""
    return list(iter_source_files(repository_path))


def get_repository_path(repository_id: str):
    import uuid

    try:
        normalized_id = str(uuid.UUID(repository_id))
    except ValueError:
        raise ValueError("Invalid repository ID")

    path = (REPOSITORY_DIR / normalized_id).resolve()

    if not path.is_dir() or not (path / ".git").is_dir():
        raise ValueError("Repository not found")

    return str(path)

def delete_repository(repository_id: str) -> bool:
    """Delete one cloned repository from disk. Returns True if it existed."""
    import shutil
    import stat

    normalized_id = str(uuid.UUID(repository_id))
    root = REPOSITORY_DIR.resolve()
    target = (root / normalized_id).resolve()

    if target.parent != root or not target.is_dir():
        return False

    def make_writable(func, path, _exc):
        # .git object files are read-only on some platforms.
        os.chmod(path, stat.S_IWRITE)
        func(path)

    shutil.rmtree(target, onerror=make_writable)
    (Path("repo_profiles") / f"{normalized_id}.json").unlink(missing_ok=True)
    _delete_vector_collection(normalized_id)
    return True


def _delete_vector_collection(repository_id: str) -> None:
    """Drop the repository's embedding collection so no index data lingers."""
    try:
        from app.services.vector_service import _get_client

        client = _get_client()
        if client is not None:
            client.delete_collection(f"repo_{repository_id.replace('-', '')}")
    except Exception:
        pass  # no collection, or vector store unavailable
