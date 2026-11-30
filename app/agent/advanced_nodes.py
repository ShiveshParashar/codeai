import json
import logging

from app.agent.tool_selector import select_tools
from app.agent.tool_executor import execute_selected_tools
from app.agent.prompts import SYSTEM_PROMPT

from app.services.llm_service import generate_agent_response

logger = logging.getLogger(__name__)


def planner_node(state):
    """Choose the investigation tools."""

    plan = select_tools(state["question"])

    return {
        "tool_plan": plan
    }


def executor_node(state):
    """Execute the selected repository tools."""

    try:
        results = execute_selected_tools(
            repository_id=state["repository_id"],
            plan=state["tool_plan"],
            question=state["question"]
        )

        return {
            "tool_results": results
        }

    except Exception as exc:
        logger.exception("Tool execution failed")

        return {
            "tool_results": {},
            "errors": state.get("errors", []) + [
                f"Tool execution failed: {exc}"
            ]
        }


def advanced_reasoning_node(state):
    """Analyze the results collected by the selected tools."""

    results = state.get("tool_results", {})

    if not results:
        return {
            "final_response": (
                "The investigation did not return repository evidence."
            )
        }

    prompt = f"""
Developer question:
{state['question']}

Selected investigation plan:
{json.dumps(state.get('tool_plan', {}), indent=2)}

Investigation results:
{json.dumps(results, indent=2, default=str)[:14000]}

Prepare an engineering investigation using only the supplied evidence.

Evidence rules:
- The repository file listing proves which files exist.
- Semantic-search matches are evidence candidates, not proof of complete behavior.
- Inspected source code is stronger evidence than search snippets or architecture names.
- A missing semantic-search result does not prove that a feature is absent.
- Only say a file, function, dependency, or mechanism is missing when the supplied file listing proves it is absent.
- If repository evidence is insufficient, explicitly say the finding is inconclusive.
- Clearly distinguish confirmed findings from assumptions.
- Never infer a complete dependency relationship from a search result alone.
- Never claim that code was executed or modified.

Required format:
# Investigation Result

## Summary
## Evidence
Use a table with real file paths and symbol names.

## Technical Analysis
## Risks
## Recommended Actions
## Suggested Tests

End with `Evidence gap: ...` only if the evidence is insufficient.
"""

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
        logger.exception("Advanced reasoning failed")

        fallback = (
            "# Investigation Result\n\n"
            "## Summary\n"
            "The repository tools completed, but the AI reasoning service returned no usable response. "
            "The findings below are limited to deterministic repository evidence.\n\n"
            "## Evidence\n"
            f"```json\n{json.dumps(results, indent=2, default=str)[:12000]}\n```\n\n"
            "## Technical Analysis\n"
            "- The evidence was collected successfully.\n"
            "- Semantic model reasoning was unavailable, so no additional interpretation was inferred.\n\n"
            "## Risks\n"
            "AI-generated recommendations remain unconfirmed.\n\n"
            "## Recommended Actions\n"
            "- Re-run the investigation after Groq is configured or available.\n"
            "- Inspect the listed repository evidence directly.\n\n"
            "## Suggested Tests\n"
            "- Re-run the same question after the reasoning service recovers.\n\n"
            "Evidence gap: AI reasoning was unavailable, although repository evidence was collected."
        )

        return {
            "errors": state.get("errors", []) + [
                f"Reasoning failed: {exc}"
            ],
            "final_response": fallback
        }
