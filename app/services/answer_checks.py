"""Checks on a finished answer, so it never points at code that is not there."""
import re
from pathlib import Path, PurePosixPath

# `path/to/file.py:42` or `file.py:10-20` (line numbers mark a claim about code).
_CITATION = re.compile(r"(?<![\w/.-])((?:[\w.-]+/)*[\w.-]+\.\w{1,8}):(\d+)(?:-(\d+))?")


def _resolve(path: str, files: list[str]) -> str | None:
    if path in files:
        return path
    matches = [f for f in files if f.endswith("/" + path)]
    return matches[0] if len(matches) == 1 else None


def _line_count(root: Path, path: str) -> int | None:
    try:
        with (root / path).open("rb") as handle:
            return sum(chunk.count(b"\n") for chunk in iter(lambda: handle.read(1 << 20), b"")) + 1
    except OSError:
        return None


def find_bad_citations(answer: str, files: list[str], root: Path) -> list[str]:
    """Citations whose file does not exist, or whose line lies past the end of it."""
    bad: list[str] = []
    seen: set[str] = set()
    for match in _CITATION.finditer(answer or ""):
        path, start, end = match.group(1), int(match.group(2)), match.group(3)
        label = match.group(0)
        if label in seen:
            continue
        seen.add(label)

        resolved = _resolve(path, files)
        if resolved is None:
            bad.append(f"`{label}` (no such file)")
            continue
        total = _line_count(root, resolved)
        last = int(end) if end else start
        if total is not None and last > total + 1:
            bad.append(f"`{label}` (file has only {total} lines)")
    return bad[:8]


def with_citation_warning(answer: str, files: list[str], root: Path) -> str:
    bad = find_bad_citations(answer, files, root)
    if not bad:
        return answer
    return (
        f"{answer}\n\n> **Could not verify these references:** {', '.join(bad)}. "
        "Treat them as unconfirmed and check the code directly."
    )


_OVERVIEW_FOLLOWUPS = [
    "Where is the main entry point?",
    "How do I run this project?",
    "What are the key dependencies?",
]


def suggest_followups(intent: str, sources: list[dict], files: list[str], limit: int = 3) -> list[str]:
    """Rule-based next questions, built from what the answer actually touched."""
    paths = [s.get("file_path") for s in sources if s.get("file_path")]
    file_paths = [p for p in dict.fromkeys(paths) if p in files]
    folders = [p for p in dict.fromkeys(paths) if p not in files]
    suggestions: list[str] = []

    if intent in {"overview", "stats", "setup"}:
        suggestions.extend(_OVERVIEW_FOLLOWUPS)
        for folder in sorted({PurePosixPath(f).parts[0] for f in files if "/" in f})[:2]:
            suggestions.append(f"What does the `{folder}/` folder do?")
    elif intent == "path" and folders:
        suggestions.append(f"What is the most important file in `{folders[0]}`?")
        suggestions.append(f"Which files outside `{folders[0]}` depend on it?")
    elif file_paths:
        name = file_paths[0]
        suggestions.append(f"What depends on `{name}`?")
        if intent != "file":
            suggestions.append(f"Explain `{name}` in detail")
        suggestions.append(f"Which tests cover `{name}`?")
    suggestions.extend(_OVERVIEW_FOLLOWUPS)

    unique = list(dict.fromkeys(suggestions))
    return unique[:limit]
