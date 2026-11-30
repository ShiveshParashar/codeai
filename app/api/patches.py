
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.agent.improvement.approval_service import (
    approve_and_apply_patch
)

router = APIRouter(tags=["Patch Approval"])


class PatchApprovalRequest(BaseModel):

    file_path: str = Field(
        ...,
        min_length=1,
        max_length=300
    )

    patch: str = Field(
        ...,
        min_length=1,
        max_length=100000
    )

    approved: bool = False


@router.post(
    "/repositories/{repository_id}/agent/apply-patch"
)
def apply_approved_patch(
    repository_id: str,
    request: PatchApprovalRequest
):

    try:

        return approve_and_apply_patch(
            repository_id=repository_id,
            file_path=request.file_path,
            patch=request.patch,
            approved=request.approved
        )

    except ValueError as exc:

        raise HTTPException(
            status_code=404,
            detail=str(exc)
        )

    except Exception as exc:

        raise HTTPException(
            status_code=500,
            detail=f"Patch application failed: {str(exc)}"
        )
