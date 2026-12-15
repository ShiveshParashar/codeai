from pathlib import Path

from app.services.agent_tools import TOOLS, RepoTools
from app.services.answer_checks import find_bad_citations, suggest_followups, with_citation_warning

FILES = ["app/main.py", "app/api/routes.py", "web/server.js", "tests/test_main.py", "Dockerfile", "db/schema.sql"]


def _repo(tmp_path: Path) -> Path:
    for rel in FILES:
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
    (tmp_path / "app/main.py").write_text("a\nb\nc\n")
    (tmp_path / "app/api/routes.py").write_text(
        "from fastapi import APIRouter\nrouter = APIRouter()\n\n"
        "@router.get('/health')\ndef health():\n    return 1\n\n"
        "@router.post('/items')\ndef add():\n    return 2\n"
    )
    (tmp_path / "web/server.js").write_text("app.get('/ping', (req, res) => res.send('ok'))\n")
    (tmp_path / "tests/test_main.py").write_text("def test():\n    pass\n")
    (tmp_path / "Dockerfile").write_text("FROM python\n")
    (tmp_path / "db/schema.sql").write_text("create table t(id int);\n")
    return tmp_path


def _tools(tmp_path, monkeypatch):
    root = _repo(tmp_path)
    monkeypatch.setattr("app.services.repository_service.get_repository_path", lambda _id: str(root))
    monkeypatch.setattr("app.services.repo_profile_service.ensure_profile", lambda _id: {"files": FILES})
    return RepoTools("r1")


def test_tools_registered():
    names = {t["function"]["name"] for t in TOOLS}
    assert {"find_files", "list_endpoints"} <= names


def test_find_files_by_name_glob_and_miss(tmp_path, monkeypatch):
    tools = _tools(tmp_path, monkeypatch)
    assert "Dockerfile" in tools.run("find_files", {"pattern": "dockerfile"})
    assert "db/schema.sql" in tools.run("find_files", {"pattern": "*.sql"})
    out = tools.run("find_files", {"pattern": "test_*.py"})
    assert "tests/test_main.py" in out and "1 file(s)" in out
    assert tools.run("find_files", {"pattern": "nothing"}).startswith("No file matches")


def test_list_endpoints_finds_python_and_js_routes(tmp_path, monkeypatch):
    tools = _tools(tmp_path, monkeypatch)
    out = tools.run("list_endpoints", {})
    assert "app/api/routes.py:4" in out and "/health" in out
    assert "/items" in out
    assert "web/server.js:1" in out
    assert "no route" in tools.run("list_endpoints", {"path": "tests"}).lower()


def test_bad_citations_detected(tmp_path):
    root = _repo(tmp_path)
    answer = "See `app/main.py:2`, `app/ghost.py:10`, `app/main.py:500` and main.py:1-2."
    bad = find_bad_citations(answer, FILES, root)
    assert any("ghost.py:10" in b and "no such file" in b for b in bad)
    assert any("main.py:500" in b and "only" in b for b in bad)
    assert not any("app/main.py:2`" in b for b in bad)


def test_citation_warning_only_when_needed(tmp_path):
    root = _repo(tmp_path)
    good = "Works, see app/main.py:1."
    assert with_citation_warning(good, FILES, root) == good
    assert "Could not verify" in with_citation_warning("see nope/x.py:3", FILES, root)


def test_suggestions_follow_intent():
    overview = suggest_followups("overview", [], FILES)
    assert "Where is the main entry point?" in overview and len(overview) == 3
    code = suggest_followups("code", [{"file_path": "app/main.py"}], FILES)
    assert code[0] == "What depends on `app/main.py`?"
    folder = suggest_followups("path", [{"file_path": "app"}], FILES)
    assert "`app`" in folder[0]


# ---------- speed ----------

import time as _time

from app.services import agent_loop, agent_service


def test_repeat_question_is_served_from_cache(monkeypatch):
    calls = []
    monkeypatch.setattr(agent_service, "ensure_profile", lambda _id: {"files": []})
    monkeypatch.setattr(
        agent_service, "_answer_question_raw",
        lambda *a, **k: calls.append(1) or {"answer": "A", "sources": [], "intent": "code", "steps": []},
    )
    monkeypatch.setattr("app.services.repository_service.get_repository_path", lambda _id: "/nonexistent")

    first = agent_service.answer_question("r1", "How does it work?")
    again = agent_service.answer_question("r1", "  how does   it WORK? ")
    other = agent_service.answer_question("r2", "How does it work?")
    assert len(calls) == 2 and again["cached"] is True and "cached" not in first and other["answer"] == "A"


def test_cache_expires_and_is_bounded(monkeypatch):
    key = agent_service._cache_key("r", "q", None)
    agent_service._cache_put(key, {"answer": "x"})
    assert agent_service._cache_get(key)["answer"] == "x"
    monkeypatch.setattr(agent_service, "_CACHE_TTL_SECONDS", -1)
    assert agent_service._cache_get(key) is None

    monkeypatch.setattr(agent_service, "_CACHE_MAX_ENTRIES", 3)
    for i in range(6):
        agent_service._cache_put(("r", str(i), ()), {"answer": str(i)})
    assert len(agent_service._answer_cache) == 3


def test_history_changes_the_cache_key():
    a = agent_service._cache_key("r", "explain more", [{"role": "user", "content": "about auth"}])
    b = agent_service._cache_key("r", "explain more", [{"role": "user", "content": "about db"}])
    assert a != b


def test_folder_digest_is_enough_for_a_fast_answer():
    digest = "FOLDER SUMMARY pkg: 3 files\nSource files:\n- pkg/a.py"
    assert agent_service._evidence_is_complete("path", digest)
    assert not agent_service._evidence_is_complete("path", digest + "\n... and 9 more source files")
    assert not agent_service._evidence_is_complete("path", "no digest here")


def test_time_budget_stops_investigating(monkeypatch):
    """After the budget, the agent answers from evidence instead of calling more tools."""
    class Call:
        id = "1"
        class function:
            name = "grep"
            arguments = '{"pattern": "x"}'

    class Msg:
        content = ""
        tool_calls = [Call]

    class Resp:
        choices = [type("C", (), {"message": Msg})]

    created = []
    monkeypatch.setattr(agent_loop, "create_with_retry", lambda *a, **k: created.append(1) or Resp)
    monkeypatch.setattr(agent_loop, "_get_client", lambda: object())
    monkeypatch.setattr(agent_loop, "TIME_BUDGET_SECONDS", -1)
    monkeypatch.setattr(agent_loop, "_answer_from_evidence", lambda *a, **k: "final from evidence")

    class FakeTools:
        steps, sources = [], []
        def run(self, name, args):
            return "result"

    monkeypatch.setattr(agent_loop, "RepoTools", lambda _id: FakeTools())
    out = agent_loop.run_agent("r", "q?", "ctx")
    assert out["answer"] == "final from evidence"
    assert len(created) == 1  # one investigation step, then the budget cut it off
