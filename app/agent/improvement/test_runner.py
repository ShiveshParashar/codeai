
import ast
from pathlib import Path


def validate_python_source(source_code: str) -> dict:

    try:
        ast.parse(source_code)

        return {
            "valid": True,
            "message": "Python syntax validation passed."
        }

    except SyntaxError as exc:

        return {
            "valid": False,
            "message": "Python syntax validation failed.",
            "line": exc.lineno,
            "error": exc.msg
        }


def validate_source_file(file_path: str) -> dict:

    path = Path(file_path)

    if path.suffix != ".py":
        return {
            "valid": False,
            "message": "Only Python files are currently supported."
        }

    try:
        source = path.read_text(encoding="utf-8")

        return validate_python_source(source)

    except OSError as exc:
        return {
            "valid": False,
            "message": str(exc)
        }
