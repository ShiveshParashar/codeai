from fastapi import BackgroundTasks, FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles
from pathlib import PurePosixPath, Path

# Release 1 API routers
from app.api.repository import router as repository_router
from app.api.indexing import router as indexing_router
from app.api.search import router as search_router
from app.api.ask import router as ask_router
from app.api.improvements import router as improvements_router
from app.api.patches import router as patches_router
from app.api.test_reports import router as test_reports_router
from app.dashboard.dashboard import router as dashboard_router

# Release 2 API routers
from app.api.dependencies import router as dependency_router
from app.api.graph import router as graph_router
from app.api.impact import router as impact_router
from app.api.history import router as history_router
from app.api.bugs import router as bugs_router
from app.api.agent import router as agent_router


# Initialize FastAPI application
app = FastAPI(
    title="CodeMind AI",
    description="AI Codebase Knowledge and Engineering Intelligence Platform",
    version="2.0.0"
)


# CORS configuration
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# Serve React frontend assets
FRONTEND_ASSETS = Path(__file__).resolve().parent.parent / "frontend" / "dist" / "assets"
if FRONTEND_ASSETS.is_dir():
    app.mount("/assets", StaticFiles(directory=FRONTEND_ASSETS), name="react-assets")


# Register Release 1 routers
app.include_router(repository_router)
app.include_router(indexing_router)
app.include_router(search_router)
app.include_router(ask_router)
app.include_router(agent_router)



# Register Release 2 routers
app.include_router(dependency_router)
app.include_router(graph_router)
app.include_router(impact_router)
app.include_router(history_router)
app.include_router(bugs_router)
app.include_router(improvements_router)
app.include_router(patches_router)
app.include_router(test_reports_router)
app.include_router(dashboard_router)


# Home endpoint
@app.get("/")
def home():
    return RedirectResponse(url="/dashboard", status_code=307)


# Health check endpoint
@app.get("/health")
def health():
    return {
        "status": "healthy",
        "application": "CodeMind AI"
    }


def _prepare_repository(repository_id: str, background_tasks: BackgroundTasks) -> None:
    """Build the repo profile now (cheap) and embed code in the background."""
    from app.services.indexing_service import index_repository
    from app.services.repo_profile_service import ensure_profile

    ensure_profile(repository_id)

    def run_index():
        try:
            index_repository(repository_id)
        except Exception as exc:  # repo may be deleted mid-index
            print("Background indexing failed:", exc)

    background_tasks.add_task(run_index)


@app.post("/api/repo/connect")
def api_repo_connect(payload: dict, background_tasks: BackgroundTasks):
    from app.services.repository_service import clone_repository, get_source_files

    repo_url = str(payload.get("github_url", "")).strip()
    if not repo_url:
        raise HTTPException(status_code=422, detail="GitHub repository URL is required")

    try:
        result = clone_repository(
            repo_url,
            branch=str(payload.get("branch") or "") or None,
            access_token=str(payload.get("access_token") or "") or None,
        )
        files = get_source_files(result["repository_path"])
        _prepare_repository(result["repository_id"], background_tasks)
        return {
            "message": "Repository connected successfully",
            "repository_id": result["repository_id"],
            "repo_id": result["repository_id"],
            "repo_name": repo_url.rstrip("/").split("/")[-1],
            "github_url": repo_url,
            "total_files": len(files),
            "branch": payload.get("branch"),
        }
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/repo/cleanup")
def api_repo_cleanup(payload: dict):
    """Remove a repository clone (and its cached graph) when its session ends."""
    from app.dashboard.dependency_graph_service import invalidate_graph_cache
    from app.services.repository_service import delete_repository

    repo_id = str(payload.get("repo_id", "")).strip()

    try:
        deleted = delete_repository(repo_id)
    except ValueError:
        raise HTTPException(status_code=422, detail="Invalid repository id")

    invalidate_graph_cache(repo_id)
    from app.services.tour_service import invalidate_tour

    invalidate_tour(repo_id)
    from app.services.tour_ask_service import invalidate_ask

    invalidate_ask(repo_id)
    return {"repo_id": repo_id, "deleted": deleted}


@app.get("/api/repo/graph")
def api_repo_graph(repo_id: str):
    """Initial graph: the repository node and its top-level entries only.

    Deeper levels are loaded on click via /api/repo/graph/children, so the
    cost stays flat however large the repository is.
    """
    from app.dashboard.dependency_graph_service import get_lazy_graph_children
    from app.services.repo_profile_service import ensure_profile

    try:
        graph = get_lazy_graph_children(repo_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))

    profile = ensure_profile(repo_id) or {}
    return {
        **graph,
        "repo_id": repo_id,
        "number_of_files": profile.get("total_files", 0),
        "number_of_folders": profile.get("total_folders", 0),
        "total_nodes": profile.get("total_files", 0) + profile.get("total_folders", 0),
        "lazy": True,
    }


@app.get("/api/repo/graph/children")
def api_repo_graph_children(repo_id: str, parent_id: str, offset: int = 0):
    from app.dashboard.dependency_graph_service import get_lazy_graph_children

    try:
        return get_lazy_graph_children(repo_id, parent_id, offset=offset)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@app.get("/api/graph/cycles")
def api_graph_cycles(repo_id: str):
    """Circular dependencies: import cycles between files and (approximate) call cycles."""
    from app.dashboard.dependency_graph_service import get_cycles_graph

    try:
        return get_cycles_graph(repo_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@app.post("/api/tour/generate")
def api_tour_generate(payload: dict):
    """An ordered guided tour (6 to 10 stops) of the connected repository."""
    from app.services.tour_service import TourError, generate_tour

    repo_id = str(payload.get("repo_id", "")).strip()
    if not repo_id:
        raise HTTPException(status_code=422, detail="Connect a repository first.")

    try:
        return generate_tour(repo_id, refresh=bool(payload.get("refresh")))
    except TourError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except (ValueError, FileNotFoundError) as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@app.post("/api/tour/ask")
def api_tour_ask(payload: dict):
    """A short custom tour that answers a question such as "show me how payments work"."""
    from app.services.tour_ask_service import ask_tour
    from app.services.tour_service import TourError

    repo_id = str(payload.get("repo_id", "")).strip()
    if not repo_id:
        raise HTTPException(status_code=422, detail="Connect a repository first.")

    try:
        return ask_tour(repo_id, str(payload.get("question", "")))
    except TourError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except (ValueError, FileNotFoundError) as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@app.post("/api/impact/analyze")
def api_impact_analyze(payload: dict):
    """Blast radius of a pull request or of the difference between two refs."""
    from app.services.impact_service import ImpactError, analyze

    repo_id = str(payload.get("repo_id", "")).strip()
    if not repo_id:
        raise HTTPException(status_code=422, detail="Connect a repository first.")

    try:
        return analyze(
            repo_id,
            pr_url=str(payload.get("pr_url") or ""),
            base=str(payload.get("base") or ""),
            head=str(payload.get("head") or ""),
            token=str(payload.get("access_token") or ""),
        )
    except ImpactError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except (ValueError, FileNotFoundError) as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@app.get("/api/graph/filter")
def api_graph_filter(repo_id: str, query: str):
    from app.dashboard.dependency_graph_service import filter_repository_graph

    if not query.strip():
        raise HTTPException(status_code=422, detail="Query cannot be empty")

    try:
        graph = filter_repository_graph(repo_id, query)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))

    return {
        "repo_id": repo_id,
        "query": query,
        "nodes": graph["nodes"],
        "edges": graph["edges"],
        "targets": graph["targets"],
        "total_matches": graph["total_matches"],
        "status": graph["status"],
    }


@app.post("/api/agent/chat")
def api_agent_chat(payload: dict):
    from app.api.agent import AgentChatRequest, agent_chat

    try:
        request = AgentChatRequest(
            repo_id=str(payload.get("repo_id", "")).strip(),
            question=str(payload.get("question", "")).strip(),
            history=payload.get("history") or [],
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))

    return agent_chat(request)