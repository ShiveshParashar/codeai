
import subprocess
from pathlib import Path


def validate_patch_against_repository(
    repository_path: str,
    file_path: str,
    patch: str
) -> dict:

    root = Path(repository_path).resolve()
    target = (root / file_path).resolve()

    try:
        target.relative_to(root)
    except ValueError:
        return {
            "valid": False,
            "message": "File is outside the repository."
        }

    if not target.is_file() or target.suffix != ".py":
        return {
            "valid": False,
            "message": "Target must be an existing Python file."
        }

    if target.is_symlink():
        return {
            "valid": False,
            "message": "Symbolic link targets are not supported."
        }

    if len(patch) > 100_000:
        return {
            "valid": False,
            "message": "Patch is too large."
        }

    if "\x00" in patch:
        return {
            "valid": False,
            "message": "Invalid patch content."
        }

    # Reject patches that refer to multiple files.
    headers = [
        line[4:].split("\t", 1)[0]
        for line in patch.splitlines()
        if line.startswith(("--- ", "+++ "))
    ]

    normalized = []

    for header in headers:
        if header == "/dev/null":
            continue

        if header.startswith(("a/", "b/")):
            header = header[2:]

        normalized.append(header)

    if not normalized or any(
        item != file_path for item in normalized
    ):
        return {
            "valid": False,
            "message": "Patch references an unexpected file."
        }

    try:
        result = subprocess.run(
            ["git", "apply", "--check", "--whitespace=error", "-"],
            input=patch,
            cwd=root,
            capture_output=True,
            text=True,
            timeout=15
        )

        if result.returncode != 0:
            return {
                "valid": False,
                "message": result.stderr.strip()[:2000]
            }

        return {
            "valid": True,
            "message": "Patch applies cleanly to the current repository."
        }

    except subprocess.TimeoutExpired:
        return {
            "valid": False,
            "message": "Patch validation timed out."
        }


def apply_patch_to_repository(
    repository_path: str,
    file_path: str,
    patch: str
) -> dict:

    root = Path(repository_path).resolve()
    target = (root / file_path).resolve()

    try:
        target.relative_to(root)
    except ValueError:
        return {
            "success": False,
            "message": "Invalid target path."
        }

    if not target.is_file() or target.is_symlink():
        return {
            "success": False,
            "message": "Target must be an existing regular file."
        }

    # Do not overwrite pre-existing developer changes.
    status = subprocess.run(
        ["git", "status", "--porcelain", "--", file_path],
        cwd=root,
        capture_output=True,
        text=True,
        timeout=10
    )

    if status.returncode != 0:
        return {
            "success": False,
            "message": "Unable to check Git status."
        }

    if status.stdout.strip():
        return {
            "success": False,
            "message": (
                "Target file has uncommitted changes. "
                "Commit or stash them before applying the patch."
            )
        }

    validation = validate_patch_against_repository(
        repository_path,
        file_path,
        patch
    )

    if not validation["valid"]:
        return {
            "success": False,
            "message": validation["message"]
        }

    original_content = target.read_bytes()

    try:
        result = subprocess.run(
            ["git", "apply", "--whitespace=error", "-"],
            input=patch,
            cwd=root,
            capture_output=True,
            text=True,
            timeout=15
        )

        if result.returncode != 0:
            return {
                "success": False,
                "message": result.stderr.strip()[:2000]
            }

        return {
            "success": True,
            "message": "Patch applied successfully.",
            "file_path": file_path
        }

    except Exception as exc:

        # Restore the original file if an unexpected error occurs.
        target.write_bytes(original_content)

        return {
            "success": False,
            "message": f"Patch application failed: {exc}"
        }
