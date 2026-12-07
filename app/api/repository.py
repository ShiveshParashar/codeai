from collections import Counter
from pathlib import Path

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, HttpUrl

from app.services.repository_service import (
    clone_repository,
    get_source_files,
    get_repository_path,
)

router = APIRouter(
    prefix="/repositories",
    tags=["Repositories"]
)


class RepositoryRequest(BaseModel):
    github_url: HttpUrl


@router.post("/connect")
def connect_repository(request: RepositoryRequest):

    try:
        result = clone_repository(str(request.github_url))
        files = get_source_files(result["repository_path"])

        return {
            "message": "Repository connected successfully",
            "repository_id": result["repository_id"],
            "github_url": result["github_url"],
            "total_files": len(files),
            "files": [file["path"] for file in files[:30]]
        }

    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.get("/{repository_id}/structure")
def repository_structure(repository_id: str):
    try:
        root = Path(get_repository_path(repository_id))
        files = get_source_files(str(root))

        extensions = Counter(file["extension"] for file in files)
        top_level = Counter()

        for file in files:
            parts = Path(file["path"]).parts
            top_level[parts[0] if len(parts) > 1 else "root"] += 1

        return {
            "repository_id": repository_id,
            "total_files": len(files),
            "languages": dict(extensions),
            "top_level_modules": dict(top_level),
            "files": [file["path"] for file in files[:500]],
        }

    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


class RepoConnectorRequest(BaseModel):
    github_url: HttpUrl
    branch: str | None = None
    access_token: str | None = None


@router.post("/api/repo/connect")
def connect_repo_compat(request: RepoConnectorRequest):
    try:
        result = clone_repository(
            str(request.github_url),
            branch=request.branch,
            access_token=request.access_token,
        )
        source_files = get_source_files(result["repository_path"])
        return {
            "message": "Repository connected successfully",
            "repository_id": result["repository_id"],
            "repo_id": result["repository_id"],
            "repo_name": str(request.github_url).rstrip("/").split("/")[-1],
            "github_url": result["github_url"],
            "branch": request.branch,
            "total_files": len(source_files),
        }
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

