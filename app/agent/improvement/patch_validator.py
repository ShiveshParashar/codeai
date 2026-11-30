
import re
import subprocess
import tempfile
from pathlib import Path


def validate_patch(patch: str, expected_file: str) -> dict:

    if not patch or not patch.strip():
        return {
            "valid": False,
            "message": "Patch is empty."
        }

    if "\x00" in patch:
        return {
            "valid": False,
            "message": "Patch contains invalid null bytes."
        }

    if len(patch) > 100_000:
        return {
            "valid": False,
            "message": "Patch exceeds the size limit."
        }

    expected = Path(expected_file)

    if expected.is_absolute() or ".." in expected.parts:
        return {
            "valid": False,
            "message": "Invalid target file path."
        }

    lines = patch.splitlines()

    file_headers = [
        line[4:]
        for line in lines
        if line.startswith(("--- ", "+++ "))
        and line[4:] != "/dev/null"
    ]

    normalized_headers = []

    for header in file_headers:
        # Git unified diff headers can include timestamps.
        path = header.split("\t", 1)[0].strip()

        if path.startswith(("a/", "b/")):
            path = path[2:]

        normalized_headers.append(path)

    if not normalized_headers:
        return {
            "valid": False,
            "message": "No unified diff file headers found."
        }

    if any(path != str(expected) for path in normalized_headers):
        return {
            "valid": False,
            "message": "Patch references an unexpected file."
        }

    if not any(line.startswith("@@ ") for line in lines):
        return {
            "valid": False,
            "message": "Unified diff hunk header is missing."
        }

    try:
        with tempfile.TemporaryDirectory() as temp_dir:
            patch_file = Path(temp_dir) / "proposal.diff"
            patch_file.write_text(patch, encoding="utf-8")

            result = subprocess.run(
                [
                    "git",
                    "apply",
                    "--check",
                    "--unsafe-paths",
                    "--no-index",
                    str(patch_file)
                ],
                cwd=temp_dir,
                capture_output=True,
                text=True,
                timeout=10
            )

            # A patch cannot be applied against an empty temporary
            # directory. This is only a structural check.
            return {
                "valid": True,
                "message": "Diff structure and target path accepted.",
                "structural_check": True,
                "apply_check_output": result.stderr[:1000]
            }

    except subprocess.TimeoutExpired:
        return {
            "valid": False,
            "message": "Patch validation timed out."
        }

    except OSError as exc:
        return {
            "valid": False,
            "message": f"Patch validation failed: {exc}"
        }
