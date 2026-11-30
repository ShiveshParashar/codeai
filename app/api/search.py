
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.services.vector_service import search_code

router = APIRouter(
    prefix="/repositories",
    tags=["Semantic Search"]
)


class SearchRequest(BaseModel):
    query: str = Field(min_length=3, max_length=1000)
    limit: int = Field(default=5, ge=1, le=20)


@router.post("/{repository_id}/search")
def semantic_search(
    repository_id: str,
    request: SearchRequest
):

    try:
        results = search_code(
            repository_id,
            request.query,
            request.limit
        )

        return {
            "query": request.query,
            "total_results": len(results),
            "results": results
        }

    except Exception:
        raise HTTPException(
            status_code=500,
            detail="Semantic search failed"
        )
