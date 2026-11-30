
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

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
    return {
        "message": "Welcome to CodeMind AI",
        "version": "2.0.0",
        "status": "running"
    }


# Health check endpoint
@app.get("/health")
def health():
    return {
        "status": "healthy",
        "application": "CodeMind AI"
    }
