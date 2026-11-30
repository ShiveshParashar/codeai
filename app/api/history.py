
from fastapi import APIRouter, HTTPException, Query

from app.intelligence.git_intelligence import (
    extract_git_history
)

router = APIRouter(
    prefix="/repositories",
    tags=["Git Intelligence"]
)


@router.get("/{repository_id}/history")
def get_history(
    repository_id: str,
    limit: int = Query(default=50, ge=1, le=200)
):

    try:

        commits = extract_git_history(
            repository_id,
            limit
        )

        return {
            "total_commits": len(commits),
            "commits": commits
        }

    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail=str(exc)
        )
