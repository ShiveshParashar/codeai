import json
import logging

from app.agent.prompts import (
    SYSTEM_PROMPT,
    INVESTIGATION_PROMPT
)

from app.agent.tools import (
    investigate_repository,
    read_repository_file
)

from app.services.llm_service import generate_agent_response

logger = logging.getLogger(__name__)


def retrieve_node(state):
    """Search the repository for relevant code."""

    try:
        results = investigate_repository(
            repository_id=state["repository_id"],
            question=state["question"],
            limit=5
        )

        return {
            "investigation_results": results,
            "errors": state.get("errors", [])
        }

    except Exception as exc:
        logger.exception("Repository retrieval failed")

        return {
            "errors": state.get("errors", []) + [
                f"Repository retrieval failed: {str(exc)}"
            ]
        }


def inspect_node(state):
    """Read the source files found by semantic search."""

    results = state.get("investigation_results", {})
    search_results = results.get("search_results", [])

    inspected_files = []
    inspected_paths = set()

    for result in search_results:

        file_path = result.get("file_path")

        if not file_path or file_path in inspected_paths:
            continue

        inspected_paths.add(file_path)

        try:
            file_data = read_repository_file(
                repository_id=state["repository_id"],
                file_path=file_path
            )

            inspected_files.append({
                "file_path": file_data["file_path"],
                "content": file_data["content"][:2500]
            })

        except Exception as exc:
            logger.warning(
                "Could not inspect %s: %s",
                file_path,
                exc
            )

    return {
        "repository_context": inspected_files
    }


def reasoning_node(state):
    """Use Groq to generate the engineering investigation."""

    if state.get("errors"):
        return {
            "final_response": (
                "Repository investigation could not be completed.\n\n"
                + "\n".join(state["errors"])
            )
        }

    results = state.get("investigation_results", {})

    search_results = results.get("search_results", [])
    source_code = state.get("repository_context", [])

    if not search_results:
        return {
            "final_response": (
                "No relevant indexed code was found for this question. "
                "Please check that the repository has been indexed and "
                "try a more specific question."
            )
        }

    prompt = INVESTIGATION_PROMPT.format(
        repository_id=state["repository_id"],
        question=state["question"],
        search_results=json.dumps(
            search_results,
            indent=2,
            default=str
        ),
        source_code=json.dumps(
            source_code,
            indent=2,
            default=str
        )
    )

    try:
        answer = generate_agent_response(
            system_prompt=SYSTEM_PROMPT,
            user_prompt=prompt
        )

        return {
            "analysis": answer,
            "final_response": answer
        }

    except Exception as exc:
        logger.exception("Agent reasoning failed")

        return {
            "errors": state.get("errors", []) + [
                f"AI reasoning failed: {str(exc)}"
            ],
            "final_response": (
                "The repository was investigated, but Groq could not "
                "generate the final analysis."
            )
        }