from pathlib import Path

CHROMA_PATH = Path("chroma_db")
CHROMA_PATH.mkdir(exist_ok=True)

_client = None


def _get_client():
    global _client

    if _client is None:
        try:
            import chromadb
        except ImportError:
            return None

        _client = chromadb.PersistentClient(path=str(CHROMA_PATH))

    return _client


def get_collection(repository_id: str):
    client = _get_client()
    if client is None:
        return None

    collection_name = f"repo_{repository_id.replace('-', '')}"
    return client.get_or_create_collection(
        name=collection_name,
        metadata={"hnsw:space": "cosine"}
    )


EMBED_BATCH_SIZE = 256


def _embedding_text(chunk: dict) -> str:
    """Text that is embedded: a readable description first, then compact code."""
    from app.services.embedding_text import build_embedding_text

    return build_embedding_text(chunk)


def store_chunks(repository_id: str, chunks: list) -> int:
    """Embed chunks in batches and upsert them into ChromaDB."""
    collection = get_collection(repository_id)
    if collection is None or not chunks:
        return 0

    from app.services.embedding_service import generate_embeddings

    # Chunk ids can repeat (e.g. overloaded names on one line); keep the last.
    unique = list({chunk["id"]: chunk for chunk in chunks}.values())

    for offset in range(0, len(unique), EMBED_BATCH_SIZE):
        batch = unique[offset:offset + EMBED_BATCH_SIZE]
        collection.upsert(
            ids=[chunk["id"] for chunk in batch],
            embeddings=generate_embeddings([_embedding_text(c) for c in batch]),
            documents=[chunk["content"] for chunk in batch],
            metadatas=[
                {
                    "file_path": chunk["file_path"],
                    "symbol_name": chunk["symbol_name"],
                    "symbol_type": chunk["symbol_type"],
                    "execution_mode": chunk.get("execution_mode", "unknown"),
                    "language": chunk.get("language", "unknown"),
                    "start_line": chunk["start_line"],
                    "end_line": chunk["end_line"]
                }
                for chunk in batch
            ]
        )

    return len(unique)


MAX_CHUNKS_PER_FILE = 3
KEYWORD_NAME_WEIGHT = 0.35


def search_code(repository_id: str, query: str, limit=5) -> list:
    """Hybrid search: vector similarity, re-ranked by keyword matches, one file at a time.

    Fetches extra candidates, boosts chunks whose symbol or path contains the
    question's words, and keeps at most MAX_CHUNKS_PER_FILE per file so one big
    file cannot crowd out everything else. Each result includes the chunk id.
    """
    collection = get_collection(repository_id)
    if collection is None or collection.count() == 0:
        return []

    from app.services.embedding_service import generate_embedding
    from app.services.embedding_text import expand_query, keyword_score, query_keywords

    total = collection.count()
    results = collection.query(
        query_embeddings=[generate_embedding(expand_query(query))],
        n_results=min(max(limit * 3, limit + 10), total),
    )

    keywords = query_keywords(query)
    candidates = []
    for i in range(len(results["ids"][0])):
        metadata = results["metadatas"][0][i]
        content = results["documents"][0][i]
        distance = results["distances"][0][i]
        score = (1 - distance) + KEYWORD_NAME_WEIGHT * keyword_score(keywords, metadata, content)
        candidates.append({
            "id": results["ids"][0][i],
            "content": content,
            "metadata": metadata,
            "distance": distance,
            "_score": score,
        })

    candidates.sort(key=lambda item: item["_score"], reverse=True)

    per_file: dict[str, int] = {}
    output = []
    overflow = []
    for item in candidates:
        path = item["metadata"].get("file_path")
        if per_file.get(path, 0) >= MAX_CHUNKS_PER_FILE:
            overflow.append(item)
            continue
        per_file[path] = per_file.get(path, 0) + 1
        output.append(item)
    output.extend(overflow)  # only used when there are too few distinct files

    for item in output:
        item.pop("_score", None)
    return output[:limit]


def get_file_chunks(repository_id: str, file_path: str) -> list:
    """Return every chunk of one file, sorted by start line."""
    collection = get_collection(repository_id)
    if collection is None:
        return []

    try:
        results = collection.get(where={"file_path": file_path})
    except Exception:
        return []

    chunks = [
        {
            "id": results["ids"][i],
            "content": results["documents"][i],
            "metadata": results["metadatas"][i],
        }
        for i in range(len(results.get("ids", [])))
    ]

    chunks.sort(key=lambda item: item["metadata"].get("start_line", 0))
    return chunks


def find_chunks_containing(repository_id: str, text: str, limit: int = 5) -> list:
    """Exact keyword lookup: chunks that define a symbol named ``text`` or contain it."""
    collection = get_collection(repository_id)
    if collection is None or not text:
        return []

    found: dict[str, dict] = {}

    def add(results):
        for i in range(len(results.get("ids", []))):
            found.setdefault(results["ids"][i], {
                "id": results["ids"][i],
                "content": results["documents"][i],
                "metadata": results["metadatas"][i],
            })

    try:
        # Definitions first: symbol name equals the identifier or is Class.identifier.
        add(collection.get(where={"symbol_name": text}, limit=limit))
        add(collection.get(where_document={"$contains": text}, limit=limit))
    except Exception:
        pass

    return list(found.values())[:limit * 2]


def get_repo_map(repository_id: str, max_chars: int = 5000, scan_limit: int = 4000) -> str:
    """Compact 'path: symbol, symbol' map of indexed code, for README-less overviews."""
    collection = get_collection(repository_id)
    if collection is None:
        return ""

    try:
        results = collection.get(include=["metadatas"], limit=scan_limit)
    except Exception:
        return ""

    by_file: dict[str, list[str]] = {}
    for meta in results.get("metadatas", []):
        if meta.get("symbol_type") in {"doc", "config", "module"}:
            continue
        by_file.setdefault(meta["file_path"], []).append(meta["symbol_name"])

    lines = []
    size = 0
    for path in sorted(by_file):
        names = list(dict.fromkeys(by_file[path]))
        line = f"{path}: " + ", ".join(names[:12]) + (" ..." if len(names) > 12 else "")
        if size + len(line) > max_chars:
            lines.append("... (map truncated)")
            break
        lines.append(line)
        size += len(line) + 1

    return "CODE MAP (indexed symbols per file)\n" + "\n".join(lines) if lines else ""
