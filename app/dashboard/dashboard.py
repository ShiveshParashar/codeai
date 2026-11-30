from pathlib import Path

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates
from app.dashboard.analytics_service import (
    get_repository_analytics,
)

from app.services.repository_service import get_repository_path
from app.dashboard.dependency_graph_service import (
    get_dependency_graph,
)

router = APIRouter(tags=["Dashboard"])

BASE_DIR = Path(__file__).resolve().parent

templates = Jinja2Templates(
    directory=str(BASE_DIR / "templates")
)

@router.get("/dashboard/analytics/{repository_id}")
def repository_analytics(repository_id: str):
    try:
        return get_repository_analytics(repository_id)

    except ValueError as exc:
        from fastapi import HTTPException

        raise HTTPException(
            status_code=404,
            detail=str(exc),
        )

@router.get("/dashboard", response_class=HTMLResponse)
def dashboard(request: Request):
    return templates.TemplateResponse(
        request=request,
        name="index.html",
        context={}
    )
@router.get("/dashboard/dependencies/{repository_id}")
def dashboard_dependencies(repository_id: str):
    try:
        return get_dependency_graph(repository_id)

    except ValueError as exc:
        from fastapi import HTTPException

        raise HTTPException(
            status_code=404,
            detail=str(exc)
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
            "repository_path": str(repository_path)
        }

    except ValueError as exc:
        from fastapi import HTTPException

        raise HTTPException(
            status_code=404,
            detail=str(exc)
        )