from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.services.repository_service import get_repository_path


router = APIRouter(tags=["AI Engineering Agent"])


class InvestigationRequest(BaseModel):
    question: str = Field(
        ...,
        min_length=5,
        max_length=1000
    )


@router.post("/repositories/{repository_id}/agent/investigate")
def investigate(
    repository_id: str,
    request: InvestigationRequest
):
    try:
        get_repository_path(repository_id)

        try:
            from app.agent.workflow import run_investigation
        except ImportError:
            raise HTTPException(
                status_code=503,
                detail="LangGraph is not installed. Agent investigation is unavailable.",
            )

        return run_investigation(
            repository_id=repository_id,
            question=request.question,
        )

    except HTTPException:
        raise

    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))

    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail=f"Agent investigation failed: {str(exc)}",
        )


class AgentChatRequest(BaseModel):
    question: str = Field(..., min_length=5, max_length=1000)
    repo_id: str


@router.post("/api/agent/chat")
def agent_chat(request: AgentChatRequest):
    response = investigate(
        request.repo_id,
        InvestigationRequest(question=request.question),
    )

    references = []
    for file_path in response.get("files_inspected", []):
        references.append({"name": file_path, "path": file_path, "type": "file"})

    return {
        "repo_id": request.repo_id,
        "answer": response.get("result", ""),
        "response": response.get("result", ""),
        "sources": references,
        "references": references,
        "selected_tools": response.get("selected_tools", []),
    }