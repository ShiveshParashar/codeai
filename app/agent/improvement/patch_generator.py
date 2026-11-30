
import json

from app.services.llm_service import generate_agent_response


PATCH_SYSTEM_PROMPT = """
You are CodeMind AI's code improvement engineer.

Your task is to generate a safe proposed code modification.

Rules:

1. Use only the supplied source code.
2. Do not invent missing files or functions.
3. Preserve existing application behavior where possible.
4. Fix only the identified problem.
5. Generate a valid unified diff patch.
6. Do not include explanations inside the patch.
7. Do not generate shell commands.
8. Do not modify environment files or secrets.
9. If there is insufficient evidence, do not generate a patch.

Return JSON in this format:

{
    "status": "generated",
    "explanation": "Explanation of the fix",
    "patch": "unified diff content"
}

If a safe patch cannot be generated, return:

{
    "status": "rejected",
    "explanation": "Why a safe patch cannot be generated",
    "patch": ""
}
"""


def generate_patch(
    question: str,
    file_path: str,
    source_code: str
) -> dict:

    prompt = f"""
Developer request:
{question}

File path:
{file_path}

Original source code:
{source_code}

Generate a minimal unified diff for this file.

The diff must use this file path in its headers.
"""

    response = generate_agent_response(
        system_prompt=PATCH_SYSTEM_PROMPT,
        user_prompt=prompt
    )

    try:
        data = json.loads(response)

        if data.get("status") not in {"generated", "rejected"}:
            raise ValueError("Invalid patch status")

        if not isinstance(data.get("patch"), str):
            raise ValueError("Patch must be a string")

        return data

    except (json.JSONDecodeError, ValueError):
        return {
            "status": "rejected",
            "explanation": "AI returned an invalid patch response.",
            "patch": ""
        }
