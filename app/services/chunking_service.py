import re
from pathlib import PurePosixPath

from app.services.code_parser import parse_python_file
from app.services.language_chunkers import (
    block_end,
    extract_symbols,
    language_for_suffix,
)


# Languages handled by the cross-language symbol analyzer.
GENERIC_EXTENSIONS = {
    ".js", ".jsx", ".ts", ".tsx", ".java",
    ".cpp", ".c", ".h", ".hpp", ".go", ".rs",
    ".php", ".rb",
}

DOC_EXTENSIONS = {".md", ".rst", ".txt"}

CONFIG_EXTENSIONS = {
    ".json", ".yaml", ".yml", ".toml", ".ini", ".cfg", ".xml",
}

CONFIG_FILENAMES = {"dockerfile", "makefile", ".env.example"}

_HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")
_FENCE = re.compile(r"^\s*(```|~~~)")


def _suffix(file_path: str) -> str:
    return PurePosixPath(file_path).suffix.lower()


def _is_config(file_path: str) -> bool:
    name = PurePosixPath(file_path).name.lower()
    return name in CONFIG_FILENAMES or _suffix(file_path) in CONFIG_EXTENSIONS


def chunk_generic_file(file_path, content, max_chars=6000, symbol_type="module"):
    """Chunk any text file by bounded line windows with overlap.

    ``symbol_type`` is "module" for code and "config" for config files.
    """

    lines = content.splitlines()
    chunks = []
    window = 80
    overlap = 12
    symbol_name = "config" if symbol_type == "config" else "file"

    for start in range(0, len(lines), window - overlap):
        selected = lines[start:start + window]
        text = "\n".join(selected).strip()

        if not text:
            continue

        if len(text) > max_chars:
            text = text[:max_chars]

        chunks.append({
            "id": f"{file_path}:{start + 1}:{symbol_name}",
            "file_path": file_path,
            "symbol_name": symbol_name,
            "symbol_type": symbol_type,
            "start_line": start + 1,
            "end_line": min(start + len(selected), len(lines)),
            "content": text,
        })

        if start + window >= len(lines):
            break

    return chunks


def chunk_markdown_file(file_path, content, max_chars=6000):
    """One chunk per heading section; '#' inside code fences is ignored.

    Sections longer than ``max_chars`` are split on line boundaries.
    """

    lines = content.splitlines()
    sections = []  # (title, start_index, end_index_exclusive)
    title = "(intro)"
    start = 0
    in_fence = False

    for index, line in enumerate(lines):
        if _FENCE.match(line):
            in_fence = not in_fence
            continue

        if in_fence:
            continue

        heading = _HEADING.match(line)
        if heading:
            sections.append((title, start, index))
            title = heading.group(2).strip()
            start = index

    sections.append((title, start, len(lines)))

    chunks = []

    for section_title, begin, end in sections:
        piece_start = begin
        buffer = []
        size = 0

        def flush(first_line, last_line):
            text = "\n".join(buffer).strip()
            if text:
                chunks.append({
                    "id": f"{file_path}:{first_line + 1}:{section_title}",
                    "file_path": file_path,
                    "symbol_name": section_title,
                    "symbol_type": "doc",
                    "start_line": first_line + 1,
                    "end_line": max(last_line, first_line + 1),
                    "content": text,
                })

        for index in range(begin, end):
            line = lines[index]
            if buffer and size + len(line) + 1 > max_chars:
                flush(piece_start, index)
                piece_start = index
                buffer = []
                size = 0
            buffer.append(line[:max_chars])
            size += len(line) + 1

        flush(piece_start, end)

    return chunks


def chunk_source_file(file_path, content):
    """Chunk any file so that nothing in the repository is invisible.

    Python -> AST chunks; supported languages -> symbol analyzer;
    docs -> heading sections; everything else (config, Dockerfile,
    unparseable code) -> generic line windows.
    """

    if not content or not content.strip():
        return []

    suffix = _suffix(file_path)

    if suffix == ".py":
        python_chunks = chunk_python_file(file_path, content)
        if python_chunks:
            return python_chunks

    elif suffix in GENERIC_EXTENSIONS:
        from app.intelligence.cross_language_analyzer import analyze_cross_language_file

        try:
            symbols = analyze_cross_language_file(file_path, content).get("symbols", [])
        except Exception:
            symbols = []

        lines = content.splitlines()
        chunks = []
        for symbol in symbols:
            start = max(1, symbol["start_line"])
            end = max(min(len(lines), symbol["end_line"]), start)
            if end == start:
                # The analyzer records only the declaration line.
                end = block_end(lines, start, symbol.get("language"))
            text = "\n".join(lines[start - 1:end]).strip()
            if not text:
                continue
            chunks.append({
                "id": f'{file_path}:{start}:{symbol["name"]}',
                "file_path": file_path,
                "symbol_name": symbol["name"],
                "symbol_type": symbol["type"],
                "execution_mode": symbol["execution_mode"],
                "language": symbol["language"],
                "start_line": start,
                "end_line": end,
                "content": text,
            })
        if chunks:
            return chunks

    elif language_for_suffix(file_path):
        language = language_for_suffix(file_path)
        lines = content.splitlines()
        chunks = []
        for symbol in extract_symbols(file_path, content, language):
            text = "\n".join(lines[symbol["start_line"] - 1:symbol["end_line"]]).strip()
            if not text:
                continue
            chunks.append({
                "id": f'{file_path}:{symbol["start_line"]}:{symbol["name"]}',
                "file_path": file_path,
                "symbol_name": symbol["name"],
                "symbol_type": symbol["type"],
                "execution_mode": symbol["execution_mode"],
                "language": language,
                "start_line": symbol["start_line"],
                "end_line": symbol["end_line"],
                "content": text,
            })
        if chunks:
            return chunks

    elif suffix in DOC_EXTENSIONS:
        doc_chunks = chunk_markdown_file(file_path, content)
        if doc_chunks:
            return doc_chunks

    return chunk_generic_file(
        file_path,
        content,
        symbol_type="config" if _is_config(file_path) else "module",
    )


def chunk_python_file(file_path, content):

    symbols = parse_python_file(file_path, content)

    chunks = []

    for symbol in symbols:

        if not symbol["code"]:
            continue

        chunks.append({
            "id": (
                f'{file_path}:'
                f'{symbol["start_line"]}:'
                f'{symbol["name"]}'
            ),
            "file_path": file_path,
            "symbol_name": symbol["name"],
            "symbol_type": symbol["type"],
            "execution_mode": symbol.get("execution_mode", "unknown"),
            "language": symbol.get("language", "python"),
            "start_line": symbol["start_line"],
            "end_line": symbol["end_line"],
            "content": symbol["code"]
        })

    return chunks
