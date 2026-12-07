from app.services.chunking_service import chunk_source_file
from app.services.repo_profile_service import build_repo_profile, save_profile
from app.services.repository_service import (
    get_repository_path,
    iter_source_files,
)
from app.services.vector_service import store_chunks

STORE_BATCH_CHUNKS = 512
MAX_INDEXED_FILES = 20000


def index_repository(repository_id: str) -> dict:
    """Chunk and embed a repository in bounded batches, and save its profile.

    Streams files and flushes every STORE_BATCH_CHUNKS chunks, so memory use
    stays flat however large the repository is.
    """

    repository_path = get_repository_path(repository_id)

    batch: list = []
    total_files = 0
    total_chunks = 0

    for file in iter_source_files(repository_path):
        if total_files >= MAX_INDEXED_FILES:
            break
        total_files += 1

        try:
            batch.extend(chunk_source_file(file["path"], file["content"]))
        except Exception:
            # One unparseable file must not abort indexing.
            continue

        if len(batch) >= STORE_BATCH_CHUNKS:
            total_chunks += store_chunks(repository_id, batch)
            batch = []

    if batch:
        total_chunks += store_chunks(repository_id, batch)

    profile = build_repo_profile(repository_path)
    profile["repository_id"] = repository_id
    save_profile(repository_id, profile)

    return {
        "repository_id": repository_id,
        "total_files": total_files,
        "total_chunks": total_chunks,
        "languages": profile["languages"],
        "status": "indexed",
    }
