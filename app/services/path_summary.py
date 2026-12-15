"""Plain-language digests of a folder or file, built by reading the files on disk.

Works without the vector index, so "what does this folder do?" can be answered
for any repository, with or without a README.
"""
import ast
import re
from pathlib import Path, PurePosixPath

MAX_FILES_LISTED = 25
MAX_SYMBOLS_PER_FILE = 10
MAX_READ_BYTES = 200_000
README_CHARS = 700

_CODE_SUFFIXES = {
    ".py", ".js", ".jsx", ".ts", ".tsx", ".java", ".kt", ".go", ".rs", ".rb",
    ".php", ".cs", ".c", ".h", ".cpp", ".hpp", ".cc", ".swift", ".scala",
    ".vue", ".svelte", ".sh", ".sql",
}

_DEF_REGEX = re.compile(
    r"^\s*(?:export\s+)?(?:default\s+)?(?:async\s+)?(?:pub\s+)?"
    r"(?:def|class|function\*?|func|fn|fun|interface|struct|enum|type)\s+(?:\([^)]*\)\s*)?([A-Za-z_]\w*)"
    r"|^\s*(?:export\s+)?(?:const|let|var)\s+([A-Za-z_]\w*)\s*=\s*(?:async\s*)?(?:function|\()"
)
_COMMENT_REGEX = re.compile(r"^\s*(?://+|#(?!!)|/\*+|\*)\s*(.{8,160})")


def directories_of(files: list[str]) -> set[str]:
    """Every folder path (posix, no trailing slash) that contains a listed file."""
    folders: set[str] = set()
    for path in files:
        parent = PurePosixPath(path).parent
        while str(parent) not in ("", "."):
            folders.add(parent.as_posix())
            parent = parent.parent
    return folders


def _read_text(file: Path) -> str:
    try:
        if file.stat().st_size > MAX_READ_BYTES:
            return ""
        raw = file.read_bytes()
    except OSError:
        return ""
    if b"\0" in raw[:1024]:
        return ""
    return raw.decode("utf-8", errors="ignore")


def file_digest(file: Path) -> tuple[str, list[str]]:
    """(one-line purpose, top-level symbol names) for a source file."""
    text = _read_text(file)
    if not text:
        return "", []

    summary = ""
    symbols: list[str] = []

    if file.suffix.lower() == ".py":
        try:
            tree = ast.parse(text)
        except (SyntaxError, ValueError):
            tree = None
        if tree is not None:
            doc = ast.get_docstring(tree)
            if doc:
                summary = doc.strip().splitlines()[0][:160]
            for node in tree.body:
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    symbols.append(node.name + "()")
                elif isinstance(node, ast.ClassDef):
                    symbols.append(node.name)
            return summary, symbols[:MAX_SYMBOLS_PER_FILE]

    for line in text.splitlines()[:400]:
        if not summary and not symbols:
            comment = _COMMENT_REGEX.match(line)
            if comment:
                summary = comment.group(1).strip(" */")
                continue
        match = _DEF_REGEX.match(line)
        if match:
            name = match.group(1) or match.group(2)
            if name and name not in symbols:
                symbols.append(name)
                if len(symbols) >= MAX_SYMBOLS_PER_FILE:
                    break
    return summary, symbols


def _file_line(root: Path, relative: str) -> str:
    summary, symbols = file_digest(root / relative)
    line = f"- {relative}"
    if summary:
        line += f": {summary}"
    if symbols:
        line += f"  [defines: {', '.join(symbols)}]"
    return line


def summarize_path(root: Path, files: list[str], path: str) -> str:
    """Digest of a folder (or a single file) of the repository.

    ``files`` is the profile's list of repository-relative paths.
    """
    path = (path or "").strip().strip("/").replace("\\", "/")
    if path in files:
        return "FILE SUMMARY\n" + _file_line(root, path)

    prefix = f"{path}/" if path else ""
    inside = [f for f in files if f.startswith(prefix)]
    if not inside:
        return f"No folder or file named '{path}' in this repository."

    label = path or "(repository root)"
    code = [f for f in inside if PurePosixPath(f).suffix.lower() in _CODE_SUFFIXES]
    other = [f for f in inside if f not in code]

    subfolders: dict[str, int] = {}
    direct: list[str] = []
    for f in inside:
        rest = f[len(prefix):]
        if "/" in rest:
            name = rest.split("/", 1)[0]
            subfolders[name] = subfolders.get(name, 0) + 1
        else:
            direct.append(f)

    lines = [
        f"FOLDER SUMMARY {label}: {len(inside)} files "
        f"({len(code)} source, {len(other)} other)"
    ]

    readmes = sorted(
        (f for f in inside if PurePosixPath(f).name.lower().startswith("readme")),
        key=lambda f: (f.count("/"), f),
    )
    if readmes:
        text = _read_text(root / readmes[0]).strip()
        if text:
            lines.append(f"README ({readmes[0]}):\n{text[:README_CHARS]}")

    if subfolders:
        lines.append(
            "Subfolders: "
            + ", ".join(f"{name}/ ({count})" for name, count in sorted(subfolders.items())[:30])
        )

    # Shallow files first, so the folder's own modules come before deep ones.
    ordered = sorted(code, key=lambda f: (f.count("/"), f))
    listed = ordered[:MAX_FILES_LISTED]
    if listed:
        lines.append("Source files:")
        lines.extend(_file_line(root, f) for f in listed)
    if len(ordered) > len(listed):
        lines.append(f"... and {len(ordered) - len(listed)} more source files")
    if other and not code:
        lines.append("Files: " + ", ".join(PurePosixPath(f).name for f in other[:30]))
    return "\n".join(lines)
