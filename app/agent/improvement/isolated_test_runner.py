import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

from app.services.repository_service import get_repository_path


DOCKER_IMAGE = "codemind-test-runner:latest"
TEST_TIMEOUT_SECONDS = 120

IGNORED_ITEMS = {
    ".git",
    ".env",
    ".venv",
    "venv",
    "__pycache__",
    ".pytest_cache",
    "node_modules",
    "chroma_db",
    "repositories",
    "dist",
    "build",
}


def _copy_repository(source: Path, destination: Path):
    shutil.copytree(
        source,
        destination,
        ignore=shutil.ignore_patterns(*IGNORED_ITEMS),
        symlinks=False,
    )

    # Make the temporary source readable by the non-root container user.
    for current_root, directories, files in os.walk(destination):
        os.chmod(current_root, 0o755)

        for directory in directories:
            path = Path(current_root) / directory
            if not path.is_symlink():
                os.chmod(path, 0o755)

        for filename in files:
            path = Path(current_root) / filename
            if not path.is_symlink():
                os.chmod(path, 0o644)


def run_isolated_pytest(repository_id: str):
    repository_path = Path(
        get_repository_path(repository_id)
    ).resolve()

    if not shutil.which("docker"):
        return {
            "status": "unavailable",
            "message": "Docker CLI was not found. Install and start Docker Desktop.",
        }

    image_check = subprocess.run(
        ["docker", "image", "inspect", DOCKER_IMAGE],
        capture_output=True,
        text=True,
        timeout=15,
    )

    if image_check.returncode != 0:
        return {
            "status": "unavailable",
            "message": (
                f"Docker image '{DOCKER_IMAGE}' was not found. "
                "Build it using the provided Dockerfile."
            ),
        }

    with tempfile.TemporaryDirectory(prefix="codemind-test-") as temp_dir:
        workspace = Path(temp_dir) / "workspace"

        _copy_repository(repository_path, workspace)

        command = [
            "docker",
            "run",
            "--rm",
            "--network=none",
            "--read-only",
            "--tmpfs",
            "/tmp:rw,noexec,nosuid,size=128m",
            "--pids-limit=128",
            "--memory=512m",
            "--cpus=1",
            "--cap-drop=ALL",
            "--security-opt=no-new-privileges:true",
            "--user=65534:65534",
            "--mount",
            f"type=bind,source={workspace},target=/workspace,readonly",
            "--workdir",
            "/workspace",
            "--env",
            "HOME=/tmp",
            "--env",
            "PYTHONDONTWRITEBYTECODE=1",
            "--env",
            "PYTEST_ADDOPTS=-p no:cacheprovider",
            DOCKER_IMAGE,
            "python",
            "-m",
            "pytest",
            "-q",
            "-p",
            "no:cacheprovider",
        ]

        started_at = time.monotonic()

        try:
            result = subprocess.run(
                command,
                capture_output=True,
                text=True,
                timeout=TEST_TIMEOUT_SECONDS,
            )

            duration = round(time.monotonic() - started_at, 2)

            if result.returncode == 0:
                status = "passed"
            else:
                status = "failed"

            return {
                "status": status,
                "exit_code": result.returncode,
                "duration_seconds": duration,
                "stdout": result.stdout[-12000:],
                "stderr": result.stderr[-6000:],
                "timeout_seconds": TEST_TIMEOUT_SECONDS,
            }

        except subprocess.TimeoutExpired:
            return {
                "status": "timeout",
                "message": (
                    f"Test execution exceeded "
                    f"{TEST_TIMEOUT_SECONDS} seconds."
                ),
                "duration_seconds": TEST_TIMEOUT_SECONDS,
            }

        except Exception as exc:
            return {
                "status": "error",
                "message": str(exc),
            }