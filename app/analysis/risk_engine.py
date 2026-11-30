
def calculate_risk(
    dependency_count: int,
    changed_files: int,
    historical_failures: int = 0
):

    dependency_score = min(
        dependency_count * 5, 40
    )

    change_score = min(
        changed_files * 5, 30
    )

    failure_score = min(
        historical_failures * 10, 30
    )

    total_score = (
        dependency_score
        + change_score
        + failure_score
    )

    if total_score >= 70:
        risk = "HIGH"

    elif total_score >= 40:
        risk = "MEDIUM"

    else:
        risk = "LOW"

    return {
        "risk_score": total_score,
        "risk_level": risk,
        "factors": {
            "dependency_score": dependency_score,
            "change_score": change_score,
            "failure_score": failure_score
        }
    }
