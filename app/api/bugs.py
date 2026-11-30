
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.analysis.bug_investigator import investigate_bug

router = APIRouter(
    prefix="/repositories",
    tags=["Bug Investigation"]
)


class BugRequest(BaseModel):
    stack_trace: str = Field(min_length=10, max_length=20000)


@router.post("/{repository_id}/debug")
def debug_repository(
    repository_id: str,
    request: BugRequest
):

    try:

        return investigate_bug(
            repository_id,
            request.stack_trace
        )

    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail=str(exc)
        )
