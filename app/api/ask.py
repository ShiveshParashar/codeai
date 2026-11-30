from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.services.vector_service import search_code
from app.services.llm_service import generate_answer

router = APIRouter(
    prefix="/repositories",
    tags=["AI Codebase Assistant"]
)


class QuestionRequest(BaseModel):
    question: str = Field(min_length=3, max_length=2000)


def format_evidence(items: list) -> str:
    evidence = []

    for index, item in enumerate(items, start=1):
        metadata = item["metadata"]
        file_path = metadata.get("file_path", "unknown")
        symbol = metadata.get("symbol_name") or "module-level code"
        start_line = metadata.get("start_line")
        end_line = metadata.get("end_line")

        evidence.append(
            f"Reference {index}: {file_path}:"
            f"{start_line}-{end_line} ({symbol})\n"
            f"{item['content']}"
        )

    return "\n\n".join(evidence)


@router.post("/{repository_id}/ask")
def ask_codebase(repository_id: str, request: QuestionRequest):

    try:
        context = search_code(
            repository_id,
            request.question,
            limit=8
        )

        if not context:
            return {
                "question": request.question,
                "answer": "No relevant indexed code was found. Index the repository first, then ask again.",
                "sources": []
            }

        evidence = format_evidence(context)
        answer = generate_answer(request.question, evidence)

        sources = []
        seen_sources = set()

        for item in context:
            metadata = item["metadata"]
            source_key = (
                metadata.get("file_path"),
                metadata.get("start_line"),
                metadata.get("end_line")
            )

            if source_key in seen_sources:
                continue

            seen_sources.add(source_key)
            sources.append({
                "file": metadata.get("file_path"),
                "symbol": metadata.get("symbol_name"),
                "symbol_type": metadata.get("symbol_type"),
                "start_line": metadata.get("start_line"),
                "end_line": metadata.get("end_line")
            })

        return {
            "question": request.question,
            "answer": answer,
            "sources": sources,
            "retrieval_count": len(context)
        }

    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    except Exception:
        raise HTTPException(
            status_code=500,
            detail="AI question answering failed"
        )
