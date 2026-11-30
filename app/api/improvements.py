
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.agent.improvement.service import (
    propose_code_improvement
)

from app.services.repository_service import get_repository_path


router = APIRouter(tags=["AI Code Improvement"])


class ImprovementRequest(BaseModel):

    file_path: str = Field(
        ...,
        min_length=1,
        max_length=300
    )

    question: str = Field(
        ...,
        min_length=5,
        max_length=1000
    )


@router.post(
    "/repositories/{repository_id}/agent/improve"
)
def improve_code(
    repository_id: str,
    request: ImprovementRequest
):

    try:

        get_repository_path(repository_id)

        return propose_code_improvement(
            repository_id=repository_id,
            file_path=request.file_path,
            question=request.question
        )

    except ValueError as exc:

        raise HTTPException(
            status_code=404,
            detail=str(exc)
        )

    except Exception as exc:

        raise HTTPException(
            status_code=500,
            detail=f"Code improvement failed: {str(exc)}"
        )
