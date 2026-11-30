from pathlib import Path

from app.services.repository_service import (
    get_repository_path,
    get_source_files
)

from app.services.vector_service import search_code


MAX_READ_SIZE = 500_000


TEXT_LIKE_EXTENSIONS = {
    "", ".py", ".js", ".jsx", ".ts", ".tsx", ".java", ".c", ".h",
    ".cpp", ".hpp", ".go", ".rs", ".php", ".rb", ".html", ".css",
    ".sql", ".json", ".yaml", ".yml", ".toml", ".ini", ".cfg", ".conf",
    ".xml", ".md", ".txt", ".csv", ".gradle", ".properties", ".sh",
}


def search_repository_code(
    repository_id: str,
    question: str,
    limit: int = 5
):
    """
    Search repository code using existing ChromaDB embeddings.
    """

    get_repository_path(repository_id)

    if not question.strip():
        raise ValueError("Search question cannot be empty")

    limit = max(1, min(limit, 10))

    results = search_code(
        repository_id=repository_id,
        query=question,
        limit=limit
    )

    return [
        {
            "content": item["content"],
            "file_path": item["metadata"].get("file_path"),
            "symbol_name": item["metadata"].get("symbol_name"),
            "symbol_type": item["metadata"].get("symbol_type"),
            "execution_mode": item["metadata"].get("execution_mode", "unknown"),
            "language": item["metadata"].get("language", "unknown"),
            "start_line": item["metadata"].get("start_line"),
            "end_line": item["metadata"].get("end_line"),
            "distance": item.get("distance")
        }
        for item in results
    ]


def read_repository_file(
    repository_id: str,
    file_path: str
):
    """
    Safely read a file from a connected repository.
    """

    root = Path(get_repository_path(repository_id)).resolve()

    normalized = str(file_path).strip().replace("\\", "/").lstrip("./")

    repository_files = list(get_source_files(str(root)))
    available_paths = set(find_repository_files(repository_id))

    resolved_relative = None
    if normalized in available_paths:
        resolved_relative = normalized
    else:
        suffix_matches = [
            path for path in available_paths
            if path.endswith("/" + normalized) or path == normalized
        ]
        if len(suffix_matches) == 1:
            resolved_relative = suffix_matches[0]

        if resolved_relative is None:
            basename_matches = sorted(
                path for path in available_paths
                if Path(path).name == Path(normalized).name
            )
            if len(basename_matches) > 1:
                raise ValueError(
                    "Ambiguous file name. Matches: " + ", ".join(basename_matches)
                )
            raise ValueError("Requested file does not exist")

    if resolved_relative is None:
        raise ValueError("Requested file does not exist")

    requested_path = (root / resolved_relative).resolve()

    # Prevent directory traversal outside the repository.
    try:
        requested_path.relative_to(root)
    except ValueError:
        raise ValueError("File path is outside the repository")

    if not requested_path.is_file():
        raise ValueError("Requested file does not exist")

    if requested_path.name == ".env":
        raise ValueError("Environment files cannot be read")

    if requested_path.stat().st_size > MAX_READ_SIZE:
        raise ValueError("File is too large to read")

    try:
        return {
            "file_path": str(requested_path.relative_to(root)),
            "content": requested_path.read_text(
                encoding="utf-8",
                errors="replace"
            )
        }

    except OSError as exc:
        raise ValueError(f"Unable to read file: {exc}")


def list_repository_files(repository_id: str):
    """
    Return the source files available in a repository.
    """

    repository_path = get_repository_path(repository_id)

    files = get_source_files(repository_path)

    return [
        {
            "file_path": item["path"],
            "extension": item["extension"]
        }
        for item in files
    ]


def investigate_repository(
    repository_id: str,
    question: str,
    limit: int = 5
):
    """
    Combine semantic search and repository file information.
    """

    search_results = search_repository_code(
        repository_id=repository_id,
        question=question,
        limit=limit
    )

    return {
        "repository_id": repository_id,
        "question": question,
        "search_results": search_results,
        "result_count": len(search_results)
    }


def get_repository_function_inventory(repository_id: str) -> dict:
    """Return deterministic, cross-language function and method counts."""
    from collections import Counter
    from app.intelligence.dependency_engine import analyze_repository

    get_repository_path(repository_id)
    analysis = analyze_repository(repository_id)

    inventory = []
    language_counts = Counter()
    mode_counts = Counter()

    for file_result in analysis:
        language = file_result.get("language", "unknown")
        for symbol in file_result.get("symbols", []):
            if symbol.get("type") not in {"function", "async_function"} and symbol.get("kind") not in {"function", "method", "async_function"}:
                continue

            name = symbol["name"]
            mode = symbol.get("execution_mode", "unknown")
            inventory.append({
                "name": name,
                "file_path": symbol["file_path"],
                "language": symbol.get("language", language),
                "execution_mode": mode,
                "kind": symbol.get("kind", "function"),
                "start_line": symbol["start_line"],
                "end_line": symbol["end_line"],
            })
            language_counts[symbol.get("language", language)] += 1
            mode_counts[mode] += 1

    return {
        "total_functions": len(inventory),
        "language_counts": dict(sorted(language_counts.items())),
        "execution_mode_counts": dict(sorted(mode_counts.items())),
        "functions": inventory,
    }


def find_repository_files(repository_id: str) -> list:
    """List readable text-like files anywhere in the repository."""
    root = Path(get_repository_path(repository_id)).resolve()
    ignored_dirs = {
        ".git", ".venv", "venv", "node_modules", "__pycache__",
        "dist", "build", ".next", "coverage",
    }

    files = []
    for current_root, dirs, filenames in __import__("os").walk(root):
        dirs[:] = [directory for directory in dirs if directory not in ignored_dirs]
        for filename in filenames:
            path = Path(current_root) / filename
            if filename == ".env" or filename.startswith(".env."):
                continue
            if path.suffix.lower() not in TEXT_LIKE_EXTENSIONS:
                continue
            try:
                if path.stat().st_size > MAX_READ_SIZE:
                    continue
                files.append(str(path.relative_to(root)).replace("\\", "/"))
            except (OSError, ValueError):
                continue

    return sorted(files)
