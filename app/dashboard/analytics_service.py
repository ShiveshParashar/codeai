from collections import Counter
from pathlib import Path

from app.services.repository_service import (
    get_repository_path,
)


def get_repository_analytics(repository_id: str):
    root = Path(
        get_repository_path(repository_id)
    ).resolve()

    extensions = Counter()
    directories = Counter()
    total_files = 0

    ignored = {
        ".git",
        ".venv",
        "venv",
        "__pycache__",
        "node_modules",
        "dist",
        "build",
    }

    for current_root, dirs, filenames in __import__("os").walk(root):
        dirs[:] = [
            directory
            for directory in dirs
            if directory not in ignored
        ]

        for filename in filenames:
            path = Path(current_root) / filename

            if path.name == ".env":
                continue

            total_files += 1
            extensions[path.suffix.lower() or "no extension"] += 1

            relative = path.relative_to(root)

            if len(relative.parts) > 1:
                directories[relative.parts[0]] += 1

    return {
        "repository_id": repository_id,
        "total_files": total_files,
        "languages": dict(extensions.most_common(10)),
        "directories": dict(sorted(directories.items()))
    }