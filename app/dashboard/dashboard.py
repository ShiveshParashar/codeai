from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse

from app.dashboard.analytics_service import (
    get_repository_analytics,
)
from app.dashboard.dependency_graph_service import (
    get_dependency_graph,
    get_graph_children,
)
from app.services.repository_service import get_repository_path

router = APIRouter(tags=["Dashboard"])

BASE_DIR = Path(__file__).resolve().parent
FRONTEND_DIST = Path(__file__).resolve().parents[2] / "frontend" / "dist"


@router.get("/dashboard/analytics/{repository_id}")
def repository_analytics(repository_id: str):
    try:
        return get_repository_analytics(repository_id)
    except ValueError as exc:
        raise HTTPException(
            status_code=404,
            detail=str(exc),
        )


@router.get("/dashboard", response_class=HTMLResponse)
def dashboard(request: Request):
    return FileResponse(
        FRONTEND_DIST / "index.html"
    )


@router.get("/dashboard/dependencies/{repository_id}")
def dashboard_dependencies(
    repository_id: str,
    offset: int = 0,
    limit: int = 150,
    search: str | None = None,
):
    try:
        return get_dependency_graph(
            repository_id,
            offset=offset,
            limit=limit,
            search=search,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=404,
            detail=str(exc),
        )


@router.get("/dashboard/dependencies/{repository_id}/children")
def dashboard_dependency_children(repository_id: str, parent_id: str | None = None):
    """Expand-on-click: direct children of a Repository / Folder / File node."""
    try:
        return get_graph_children(repository_id, parent_id)
    except ValueError as exc:
        raise HTTPException(
            status_code=404,
            detail=str(exc),
        )


@router.get("/dashboard/repository/{repository_id}")
def repository_overview(repository_id: str):
    try:
        repository_path = Path(
            get_repository_path(repository_id)
        )

        source_files = []

        for file_path in repository_path.rglob("*"):
            if not file_path.is_file():
                continue

            if any(
                part in {
                    ".git", "venv", ".venv",
                    "node_modules", "__pycache__"
                }
                for part in file_path.parts
            ):
                continue

            if file_path.suffix.lower() in {
                ".py", ".js", ".jsx", ".ts", ".tsx",
                ".java", ".cpp", ".c", ".go", ".rs"
            }:
                source_files.append(
                    str(file_path.relative_to(repository_path))
                )

        return {
            "repository_id": repository_id,
            "total_source_files": len(source_files),
            "files": source_files[:100],
            "repository_path": str(repository_path),
        }

    except ValueError as exc:
        raise HTTPException(
            status_code=404,
            detail=str(exc),
        )