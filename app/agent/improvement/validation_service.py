
import ast

from pathlib import Path

from app.services.repository_service import get_repository_path


def validate_modified_file(
    repository_id: str,
    file_path: str
) -> dict:

    root = Path(get_repository_path(repository_id)).resolve()
    target = (root / file_path).resolve()

    try:
        target.relative_to(root)
    except ValueError:
        return {
            "valid": False,
            "message": "Invalid file path."
        }

    if not target.is_file() or target.suffix != ".py":
        return {
            "valid": False,
            "message": "Python file not found."
        }

    try:
        source = target.read_text(
            encoding="utf-8"
        )

        ast.parse(source)

        return {
            "valid": True,
            "message": "Python syntax validation passed."
        }

    except SyntaxError as exc:
        return {
            "valid": False,
            "message": exc.msg,
            "line": exc.lineno
        }
