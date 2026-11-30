from fastapi import APIRouter, HTTPException

from app.intelligence.dependency_engine import (
    analyze_repository,
    store_dependency_graph
)

router = APIRouter(
    prefix="/repositories",
    tags=["Dependency Intelligence"]
)


@router.post("/{repository_id}/dependencies/index")
def build_dependency_graph(repository_id: str):

    try:

        analysis = analyze_repository(repository_id)

        result = store_dependency_graph(
            repository_id,
            analysis
        )

        total_symbols = sum(
            len(file_result["symbols"])
            for file_result in analysis
        )
        total_calls = sum(
            len(file_result["calls"])
            for file_result in analysis
        )

        return {
            "repository_id": repository_id,
            "action": "index",
            "total_files": len(analysis),
            "total_symbols": total_symbols,
            "total_calls": total_calls,
            "index_status": result.get("status", "completed"),
            "message": "Dependency indexing completed. Load the graph to view it.",
            **result,
        }

    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail=str(exc)
        )
