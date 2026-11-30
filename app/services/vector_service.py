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


def store_chunks(repository_id: str, chunks: list):
    collection = get_collection(repository_id)
    if collection is None or not chunks:
        return 0

    from app.services.embedding_service import generate_embedding

    embeddings = [generate_embedding(chunk["content"]) for chunk in chunks]

    collection.upsert(
        ids=[chunk["id"] for chunk in chunks],
        embeddings=embeddings,
        documents=[chunk["content"] for chunk in chunks],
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
            for chunk in chunks
        ]
    )
    return len(chunks)


def search_code(repository_id: str, query: str, limit=5):
    collection = get_collection(repository_id)
    if collection is None or collection.count() == 0:
        return []

    from app.services.embedding_service import generate_embedding

    query_embedding = generate_embedding(query)
    results = collection.query(
        query_embeddings=[query_embedding],
        n_results=min(limit, collection.count())
    )

    output = []
    for i in range(len(results["ids"][0])):
        output.append({
            "content": results["documents"][0][i],
            "metadata": results["metadatas"][0][i],
            "distance": results["distances"][0][i]
        })

    return output
