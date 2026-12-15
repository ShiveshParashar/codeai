import pytest
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))


@pytest.fixture(autouse=True)
def _clear_answer_cache():
    """The answer cache is global; tests that reuse a repo id and question must not share it."""
    from app.services import agent_service

    agent_service._answer_cache.clear()
    yield
    agent_service._answer_cache.clear()
