from fastapi import APIRouter, HTTPException

from app.agent.improvement.test_report_service import (
    generate_test_report,
)

router = APIRouter(tags=["Engineering Test Reports"])


@router.post(
    "/repositories/{repository_id}/agent/run-tests"
)
def run_repository_tests(repository_id: str):
    try:
        return generate_test_report(repository_id)

    except ValueError as exc:
        raise HTTPException(
            status_code=404,
            detail=str(exc),
        )

    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail=f"Test report generation failed: {exc}",
        )