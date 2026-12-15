from pathlib import PurePosixPath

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
    history: list[dict] = Field(default_factory=list, max_length=20)


@router.post("/api/agent/chat")
def agent_chat(request: AgentChatRequest):
    """Answer any repository question (stats, docs, setup, code)."""
    from app.services.agent_service import answer_question

    try:
        get_repository_path(request.repo_id)
        result = answer_question(request.repo_id, request.question, request.history)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except Exception as exc:
        if getattr(exc, "status_code", None) == 429:
            from app.services.llm_service import _retry_delay

            minutes = max(1, round(_retry_delay(exc) / 60)) if "try again in" in str(exc) else None
            when = f" Try again in about {minutes} minute{'s' if minutes != 1 else ''}." if minutes else " Try again shortly."
            raise HTTPException(
                status_code=429,
                detail=(
                    "The AI provider's token limit was reached (your Groq plan's per-minute "
                    "or daily allowance)." + when
                ),
            )
        raise HTTPException(
            status_code=500,
            detail=f"Agent chat failed: {str(exc)}",
        )

    # `name`/`path`/`type` keep the existing UI source chips working.
    sources = [
        {
            **source,
            "name": PurePosixPath(source["file_path"] or "").name,
            "path": source["file_path"],
            "type": "file",
        }
        for source in result["sources"]
    ]

    return {
        "repo_id": request.repo_id,
        "answer": result["answer"],
        "response": result["answer"],
        "sources": sources,
        "references": sources,
        "intent": result["intent"],
        "steps": result.get("steps", []),
        "suggestions": result.get("suggestions", []),
    }
