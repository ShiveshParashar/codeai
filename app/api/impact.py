
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.intelligence.impact_analyzer import analyze_impact

router = APIRouter(
    prefix="/repositories",
    tags=["Change Impact Analysis"]
)


class ImpactRequest(BaseModel):
    symbol_name: str = Field(min_length=1, max_length=200)


@router.post("/{repository_id}/impact-analysis")
def impact_analysis(
    repository_id: str,
    request: ImpactRequest
):

    try:

        return analyze_impact(
            repository_id,
            request.symbol_name
        )

    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail=str(exc)
        )
