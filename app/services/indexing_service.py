from pathlib import Path

from app.services.repository_service import get_source_files
from app.services.chunking_service import chunk_source_file
from app.services.vector_service import store_chunks
from app.services.repository_service import (
    get_source_files,
    get_repository_path,
)


def index_repository(repository_id: str):

    repository_path = get_repository_path(repository_id)
    files = get_source_files(repository_path)

    all_chunks = []

    for file in files:
        chunks = chunk_source_file(
            file["path"],
            file["content"],
        )
        all_chunks.extend(chunks)

    total_chunks = store_chunks(
        repository_id,
        all_chunks,
    )

    return {
        "repository_id": repository_id,
        "total_files": len(files),
        "total_chunks": total_chunks,
        "status": "indexed",
    }
