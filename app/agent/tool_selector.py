import json
import logging
import re

from app.services.llm_service import generate_agent_response

logger = logging.getLogger(__name__)

PLANNER_PROMPT = """
You are the planning component of CodeMind AI.

Choose the repository investigation tools required to answer
the developer's question.

Available tools:

1. search — semantic code search.
2. list_files — list source files.
3. read_file — read a known source file.
4. architecture — discover repository structure.
5. dependencies — analyze cross-language function and dependency relationships.
6. impact — find direct and transitive dependents of a function or symbol.
7. proposed_change — analyze likely breaking effects before changing async/sync mode or an API.
8. bug — correlate a stack trace or runtime failure with source code.
9. history — inspect recent Git changes and likely regression areas.
10. function_inventory — count and classify every extracted function across supported languages.

Return ONLY valid JSON in this format:

{
    "tools": ["search", "read_file"],
    "search_queries": ["authentication implementation"],
    "file_paths": ["app/auth.py"],
    "reason": "Why these tools are needed"
}

Rules:
- Use only the available tool names.
- Always use at least one tool.
- Use search for general code questions.
- Use architecture for architecture questions.
- Use dependencies for dependency questions.
- Use function_inventory for any question asking how many functions exist, or for async/sync function counts by language.
- Use read_file only when you have a relevant file path.
- Do not invent file paths.
- Keep search_queries to a maximum of 3.
- Keep file_paths to a maximum of 3.
- Do not return Markdown or explanations outside the JSON.
"""


ALLOWED_TOOLS = {
    "search",
    "list_files",
    "read_file",
    "architecture",
    "dependencies",
    "impact",
    "proposed_change",
    "bug",
    "history",
    "function_inventory"
}


def select_tools(question: str) -> dict:
    """Ask Groq to select investigation tools."""

    question_lower = question.lower()
    has_change_effect = (
        any(term in question_lower for term in (
            "what if", "what happen", "effect", "impact", "change", "changing",
            "we change", "downgrade", "upgrade", "remove", "rename", "deprecate",
            "signature", "breaking", "replace", "modify", "refactor",
        ))
        or ("function" in question_lower and any(term in question_lower for term in (
            "file", "files", "effect", "change", "downgrade", "remove", "rename",
        )))
    )

    if has_change_effect:
        return {
            "tools": ["proposed_change", "impact", "dependencies", "search", "read_file", "list_files"],
            "search_queries": [question],
            "file_paths": [],
            "reason": "Directly routed change-effect question to impact analysis and source evidence.",
        }

    response = generate_agent_response(
        system_prompt=PLANNER_PROMPT,
        user_prompt=f"Developer question:\n{question}"
    )

    try:
        # Extract JSON if the model wraps its response in a code block.
        match = re.search(
            r"\{.*\}",
            response,
            re.DOTALL
        )

        if not match:
            raise ValueError("Planner did not return JSON")

        plan = json.loads(match.group(0))

        selected = [
            tool for tool in plan.get("tools", [])
            if tool in ALLOWED_TOOLS
        ]

        if not selected:
            selected = ["search"]

        if "search" in selected and "list_files" not in selected:
            selected.append("list_files")

        queries = plan.get("search_queries", [])
        paths = plan.get("file_paths", [])

        if not isinstance(queries, list):
            queries = []

        if not isinstance(paths, list):
            paths = []

        return {
            "tools": selected,
            "search_queries": [
                str(q)[:300] for q in queries[:3]
                if isinstance(q, str) and q.strip()
            ],
            "file_paths": [
                str(p)[:300] for p in paths[:3]
                if isinstance(p, str) and p.strip()
            ],
            "reason": str(plan.get("reason", ""))[:1000]
        }

    except Exception:
        logger.exception("Tool selection failed; using fallback")

        question_lower = question.lower()
        tools = ["search", "list_files"]

        if any(term in question_lower for term in ("how many functions", "function count", "async function", "sync function")):
            tools.append("function_inventory")
        if any(term in question_lower for term in ("effect", "impact", "change", "modify", "break", "dependents", "dependent")):
            tools.append("proposed_change")
            tools.append("dependencies")
        if any(term in question_lower for term in ("architecture", "structure", "module")):
            tools.append("architecture")

        return {
            "tools": list(dict.fromkeys(tools)),
            "search_queries": [question],
            "file_paths": [],
            "reason": "Deterministic fallback selected based on investigation keywords.",
        }
