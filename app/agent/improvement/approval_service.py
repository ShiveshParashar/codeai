
from pathlib import Path

from app.services.repository_service import get_repository_path

from app.agent.improvement.patch_applier import (
    apply_patch_to_repository
)

from app.agent.improvement.validation_service import (
    validate_modified_file
)


def approve_and_apply_patch(
    repository_id: str,
    file_path: str,
    patch: str,
    approved: bool
) -> dict:

    if not approved:
        return {
            "status": "rejected",
            "message": "Developer approval was not provided."
        }

    root = Path(get_repository_path(repository_id))

    target = (root / file_path).resolve()

    try:
        target.relative_to(root.resolve())
    except ValueError:
        return {
            "status": "rejected",
            "message": "Invalid target path."
        }

    if not target.is_file() or target.suffix != ".py":
        return {
            "status": "rejected",
            "message": "Only existing Python files are supported."
        }

    original_content = target.read_bytes()

    result = apply_patch_to_repository(
        repository_path=str(root),
        file_path=file_path,
        patch=patch
    )

    if not result["success"]:
        return {
            "status": "failed",
            "message": result["message"]
        }

    validation = validate_modified_file(
        repository_id=repository_id,
        file_path=file_path
    )

    if not validation["valid"]:

        # Restore the exact original contents.
        target.write_bytes(original_content)

        return {
            "status": "rolled_back",
            "message": "Syntax validation failed. Original file restored.",
            "validation": validation
        }

    return {
        "status": "applied",
        "message": "Patch applied and Python syntax validated.",
        "file_path": file_path,
        "validation": validation
    }
    
