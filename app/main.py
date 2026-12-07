from fastapi import FastAPI, HTTPException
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


@app.post("/api/repo/connect")
def api_repo_connect(payload: dict):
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


@app.get("/api/repo/graph")
def api_repo_graph(repo_id: str, offset: int = 0, limit: int = 150):
    from app.dashboard.dependency_graph_service import get_dependency_graph

    graph = get_dependency_graph(repo_id, offset=offset, limit=limit)
    return {
        **graph,
        "repo_id": repo_id,
        "number_of_files": sum(1 for node in graph["nodes"] if node["group"] == "File"),
        "number_of_dependencies": graph["total_edges"],
    }


@app.get("/api/graph/filter")
def api_graph_filter(repo_id: str, query: str):
    from app.dashboard.dependency_graph_service import get_dependency_graph

    normalized = query.strip().lower()
    if not normalized:
        raise HTTPException(status_code=422, detail="Query cannot be empty")

    graph = get_dependency_graph(repo_id)
    nodes = graph["nodes"]
    edges = graph["edges"]

    matches = [
        node for node in nodes
        if normalized in str(node.get("label", "")).lower()
        or normalized in str(node.get("title", "")).lower()
    ]

    if not matches:
        return {"repo_id": repo_id, "query": query, "nodes": [], "edges": [], "total_matches": 0, "status": "no_results"}

    match_ids = {node["id"] for node in matches}
    keep_ids = {node["id"] for node in nodes if node["group"] == "Repository"} | match_ids

    for match_id in match_ids:
        for edge in edges:
            if edge["from"] == match_id or edge["to"] == match_id:
                keep_ids.update((edge["from"], edge["to"]))

    for edge in edges:
        if edge["from"] in keep_ids and edge["to"] in keep_ids:
            keep_ids.update((edge["from"], edge["to"]))

    filtered_nodes = [
        {**node, "isTarget": node["id"] in match_ids}
        for node in nodes if node["id"] in keep_ids
    ]
    filtered_edges = [
        edge for edge in edges
        if edge["from"] in keep_ids and edge["to"] in keep_ids
    ]

    normalized_nodes = []
    for node in filtered_nodes:
        copy = dict(node)
        full_path = str(copy.get("label") or copy.get("title") or "")

        if copy.get("group") == "Repository":
            node_type = "repository"
        elif copy.get("group") == "File":
            node_type = "file"
            parts = PurePosixPath(full_path).parts
            copy["folderPath"] = "/".join(parts[:-1]) if len(parts) > 1 else ""
        elif "class" in str(copy.get("title", "")).lower():
            node_type = "class"
        else:
            node_type = "function"

        copy["type"] = node_type
        copy["path"] = full_path
        normalized_nodes.append(copy)

    return {
        "repo_id": repo_id,
        "query": query,
        "nodes": normalized_nodes,
        "edges": filtered_edges,
        "targets": sorted(match_ids),
        "total_matches": len(matches),
        "status": "ok",
    }


@app.post("/api/agent/chat")
def api_agent_chat(payload: dict):
    from app.agent.workflow import run_investigation

    repository_id = str(payload.get("repo_id", "")).strip()
    question = str(payload.get("question", "")).strip()

    if not repository_id:
        raise HTTPException(status_code=422, detail="repo_id is required")
    if len(question) < 5:
        raise HTTPException(status_code=422, detail="Question must contain at least 5 characters")

    try:
        response = run_investigation(repository_id, question)
        references = [
            {"name": path, "path": path, "type": "file"}
            for path in response.get("files_inspected", [])
        ]
        answer = response.get("result", "")
        return {
            "repo_id": repository_id,
            "answer": answer,
            "response": answer,
            "sources": references,
            "references": references,
        }
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Agent investigation failed: {str(exc)}")
