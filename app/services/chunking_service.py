from app.services.code_parser import parse_python_file


GENERIC_EXTENSIONS = {
    ".js", ".jsx", ".ts", ".tsx", ".java",
    ".cpp", ".c", ".h", ".hpp", ".go", ".rs",
    ".php", ".rb", ".html", ".css", ".sql",
}


def chunk_generic_file(file_path, content, max_chars=6000):
    """Chunk non-Python files by bounded line windows with overlap."""

    lines = content.splitlines()
    chunks = []
    window = 80
    overlap = 12

    for start in range(0, len(lines), window - overlap):
        selected = lines[start:start + window]
        text = "\n".join(selected).strip()

        if not text:
            continue

        if len(text) > max_chars:
            text = text[:max_chars]

        chunks.append({
            "id": f"{file_path}:{start + 1}:file",
            "file_path": file_path,
            "symbol_name": "file",
            "symbol_type": "module",
            "start_line": start + 1,
            "end_line": min(start + len(selected), len(lines)),
            "content": text,
        })

    return chunks


def chunk_source_file(file_path, content):
    suffix = "." + file_path.rsplit(".", 1)[-1].lower() if "." in file_path else ""

    if suffix == ".py":
        python_chunks = chunk_python_file(file_path, content)
        if python_chunks:
            return python_chunks

    if suffix in GENERIC_EXTENSIONS:
        from app.intelligence.cross_language_analyzer import analyze_cross_language_file

        analysis = analyze_cross_language_file(file_path, content)
        symbols = analysis.get("symbols", [])

        if symbols:
            lines = content.splitlines()
            chunks = []
            for symbol in symbols:
                start = max(1, symbol["start_line"])
                end = min(len(lines), symbol["end_line"])
                chunks.append({
                    "id": f'{file_path}:{start}:{symbol["name"]}',
                    "file_path": file_path,
                    "symbol_name": symbol["name"],
                    "symbol_type": symbol["type"],
                    "execution_mode": symbol["execution_mode"],
                    "language": symbol["language"],
                    "start_line": start,
                    "end_line": max(end, start),
                    "content": "\n".join(lines[start - 1:max(end, start)]).strip(),
                })
            return chunks

        return chunk_generic_file(file_path, content)

    return []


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
            "start_line": symbol["start_line"],
            "end_line": symbol["end_line"],
            "content": symbol["code"]
        })

    return chunks
