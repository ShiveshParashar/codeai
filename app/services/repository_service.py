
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
    ".json", ".yaml", ".yml"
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


def clone_repository(github_url: str):
    github_url = validate_github_url(github_url)

    repo_id = str(uuid.uuid4())
    destination = (REPOSITORY_DIR / repo_id).resolve()

    REPOSITORY_DIR.mkdir(exist_ok=True)

    try:
        Repo.clone_from(
            github_url,
            destination,
            depth=1,
            no_checkout=False
        )
    except Exception as exc:
        raise ValueError(f"Repository cloning failed: {exc}")

    return {
        "repository_id": repo_id,
        "repository_path": str(destination),
        "github_url": github_url
    }


def get_source_files(repository_path: str):
    root = Path(repository_path).resolve()
    files = []

    for current_root, dirs, filenames in os.walk(root):

        dirs[:] = [
            d for d in dirs
            if d not in {
                ".git", "node_modules", "venv",
                ".venv", "__pycache__", "dist",
                "build", ".next"
            }
        ]

        for filename in filenames:

            file_path = Path(current_root) / filename

            if file_path.suffix.lower() not in ALLOWED_EXTENSIONS:
                continue

            try:
                if file_path.stat().st_size > MAX_FILE_SIZE:
                    continue

                relative_path = file_path.relative_to(root)

                content = file_path.read_text(
                    encoding="utf-8",
                    errors="ignore"
                )

                files.append({
                    "path": str(relative_path),
                    "content": content,
                    "extension": file_path.suffix.lower()
                })

            except (OSError, ValueError):
                continue

    return files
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