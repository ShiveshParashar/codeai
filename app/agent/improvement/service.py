
from pathlib import Path

from app.services.repository_service import get_repository_path

from app.agent.tools import read_repository_file

from app.agent.improvement.patch_generator import generate_patch

from app.agent.improvement.patch_validator import validate_patch

from app.agent.improvement.test_runner import validate_python_source


def propose_code_improvement(
    repository_id: str,
    file_path: str,
    question: str
):

    root = Path(get_repository_path(repository_id)).resolve()

    file_data = read_repository_file(
        repository_id=repository_id,
        file_path=file_path
    )

    source_code = file_data["content"]

    if Path(file_path).suffix != ".py":
        return {
            "status": "unsupported",
            "message": "Initial patch validation supports Python files only."
        }

    patch_result = generate_patch(
        question=question,
        file_path=file_path,
        source_code=source_code
    )

    if patch_result["status"] != "generated":
        return patch_result

    validation = validate_patch(
        patch=patch_result["patch"],
        expected_file=file_path
    )

    if not validation["valid"]:
        return {
            "status": "rejected",
            "explanation": validation["message"],
            "patch": ""
        }

    return {
        "status": "proposed",
        "repository_id": repository_id,
        "file_path": file_path,
        "explanation": patch_result["explanation"],
        "patch": patch_result["patch"],
        "validation": validation,
        "original_syntax": validate_python_source(source_code),
        "modified": False
    }
