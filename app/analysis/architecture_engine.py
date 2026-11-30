
from pathlib import Path

from app.services.repository_service import get_repository_path


def discover_architecture(repository_id: str):

    root = Path(get_repository_path(repository_id))

    architecture = {}

    ignored = {
        ".git", "venv", ".venv",
        "__pycache__", "node_modules",
        "dist", "build"
    }

    for path in root.rglob("*"):

        if not path.is_file():
            continue

        if any(part in ignored for part in path.parts):
            continue

        relative = path.relative_to(root)

        parts = relative.parts

        if len(parts) == 1:
            module = "root"
        else:
            module = parts[0]

        architecture.setdefault(
            module, []
        ).append(str(relative))

    return {
        "repository_id": repository_id,
        "total_modules": len(architecture),
        "architecture": architecture
    }
