
from fastapi import APIRouter, HTTPException

from app.services.indexing_service import index_repository

router = APIRouter(
    prefix="/repositories",
    tags=["Code Indexing"]
)


@router.post("/{repository_id}/index")
def index_codebase(repository_id: str):

    try:
        return index_repository(repository_id)

    except ValueError as exc:
        raise HTTPException(
            status_code=404,
            detail=str(exc)
        )

    except Exception:
        raise HTTPException(
            status_code=500,
            detail="Repository indexing failed"
        )
