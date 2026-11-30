from datetime import datetime, timezone

from app.agent.improvement.isolated_test_runner import (
    run_isolated_pytest,
)
from app.services.repository_service import get_repository_path


def generate_test_report(repository_id: str):
    # Confirm that the repository exists before starting.
    get_repository_path(repository_id)

    test_result = run_isolated_pytest(repository_id)

    status = test_result.get("status", "error")

    if status == "passed":
        recommendation = "The Pytest suite completed successfully."
    elif status == "failed":
        recommendation = (
            "Review the failed test output and fix the reported failures."
        )
    elif status == "timeout":
        recommendation = (
            "The test suite exceeded its execution time limit. "
            "Review slow or potentially hanging tests."
        )
    else:
        recommendation = (
            "Test execution could not be completed. "
            "Check the Docker setup and returned error details."
        )

    return {
        "repository_id": repository_id,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "overall_status": status,
        "test_execution": test_result,
        "engineering_recommendation": recommendation,
    }