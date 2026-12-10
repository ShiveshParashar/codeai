import pytest

from app.dashboard import dependency_graph_service as graph_service
from app.graph import graph_sync, neo4j_service
from app.services import agent_tools, repo_profile_service

RID = "0f8fad5b-d9cb-469f-a165-70867728950e"


@pytest.fixture
def repo(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    root.mkdir()
    (root / "core.py").write_text("def core():\n    return 1\n")
    (root / "api.py").write_text("from core import core\n\n\ndef api():\n    return core()\n")
    (root / "main.py").write_text("import api\n")
    monkeypatch.setattr("app.services.repository_service.get_repository_path", lambda _id: str(root))
    monkeypatch.setattr(graph_service, "get_repository_path", lambda _id: str(root))
    monkeypatch.setattr("app.intelligence.dependency_engine.get_repository_path", lambda _id: str(root))
    monkeypatch.setattr(repo_profile_service, "PROFILE_DIR", tmp_path / "profiles")
    graph_service.invalidate_graph_cache()
    return root


def test_file_dependencies_tool_uses_neo4j_when_it_answers(repo, monkeypatch):
    seen = {}

    def fake(repository_id, path, direction, **_):
        seen.update(repository_id=repository_id, path=path, direction=direction)
        return [{"path": "api.py", "distance": 1}, {"path": "main.py", "distance": 2}]

    monkeypatch.setattr(neo4j_service, "query_file_relations", fake)
    out = agent_tools.RepoTools(RID).run("file_dependencies", {"path": "core.py"})

    assert "Neo4j graph database" in out
    assert "api.py (distance 1)" in out and "main.py (distance 2)" in out
    assert seen == {"repository_id": RID, "path": "core.py", "direction": "imported_by"}


def test_file_dependencies_tool_falls_back_to_static_analysis(repo, monkeypatch):
    monkeypatch.setattr(neo4j_service, "query_file_relations", lambda *a, **k: None)
    tools = agent_tools.RepoTools(RID)

    dependents = tools.run("file_dependencies", {"path": "core.py"})
    assert "static import analysis" in dependents
    assert "api.py (distance 1)" in dependents
    assert "main.py (distance 2)" in dependents

    imports = tools.run("file_dependencies", {"path": "main.py", "direction": "imports"})
    assert "api.py (distance 1)" in imports and "core.py (distance 2)" in imports


def test_file_dependencies_tool_reports_unknown_file(repo, monkeypatch):
    monkeypatch.setattr(neo4j_service, "query_file_relations", lambda *a, **k: None)
    out = agent_tools.RepoTools(RID).run("file_dependencies", {"path": "nope.py"})
    assert "File not found" in out


def test_sync_is_a_noop_without_neo4j(monkeypatch):
    monkeypatch.setattr(neo4j_service, "is_configured", lambda: False)
    assert graph_sync.sync_repository_graph("r1") is False
    status = graph_sync.get_status("r1")
    assert status["state"] == "disabled" and status["configured"] is False


def test_sync_reports_unreachable_database(monkeypatch):
    monkeypatch.setattr(neo4j_service, "is_configured", lambda: True)
    monkeypatch.setattr(neo4j_service, "verify_connection", lambda: False)
    assert graph_sync.sync_repository_graph("r2") is False
    assert graph_sync.get_status("r2")["state"] == "unreachable"


def test_sync_stores_graph_and_imports(repo, monkeypatch):
    import app.intelligence.dependency_engine as engine

    calls = {}
    monkeypatch.setattr(neo4j_service, "is_configured", lambda: True)
    monkeypatch.setattr(neo4j_service, "verify_connection", lambda: True)
    monkeypatch.setattr(neo4j_service, "create_constraints", lambda: calls.setdefault("constraints", True))
    monkeypatch.setattr(
        neo4j_service, "store_import_edges",
        lambda rid, edges: calls.update(edges=edges) or len(edges),
    )
    monkeypatch.setattr(
        engine, "store_dependency_graph",
        lambda rid, analysis: {"status": "success", "total_files": len(analysis), "total_symbols": 3},
    )

    assert graph_sync.sync_repository_graph(RID) is True
    status = graph_sync.get_status(RID)
    assert status["state"] == "ready" and status["files"] == 3 and status["imports"] == 2

    pairs = {(e["from"], e["to"]) for e in calls["edges"]}
    assert (f"file:{RID}:api.py", f"file:{RID}:core.py") in pairs
    assert (f"file:{RID}:main.py", f"file:{RID}:api.py") in pairs


def test_sync_failure_is_recorded_not_raised(repo, monkeypatch):
    import app.intelligence.dependency_engine as engine

    monkeypatch.setattr(neo4j_service, "is_configured", lambda: True)
    monkeypatch.setattr(neo4j_service, "verify_connection", lambda: True)
    monkeypatch.setattr(neo4j_service, "create_constraints", lambda: None)

    def boom(*_):
        raise RuntimeError("db down")

    monkeypatch.setattr(engine, "store_dependency_graph", boom)
    assert graph_sync.sync_repository_graph(RID) is False
    assert graph_sync.get_status(RID)["state"] == "failed"


def test_cleanup_removes_the_stored_graph(monkeypatch):
    removed = []
    monkeypatch.setattr(neo4j_service, "delete_repository_graph", lambda rid: removed.append(rid) or True)
    graph_sync._status["gone"] = {"state": "ready"}
    assert graph_sync.forget("gone") is True
    assert removed == ["gone"] and "gone" not in graph_sync._status



def test_store_graph_uses_a_few_batched_writes(repo, monkeypatch):
    import app.intelligence.dependency_engine as engine

    (repo / "pkg").mkdir()
    for i in range(30):
        (repo / "pkg" / f"m{i}.py").write_text(f"def f{i}():\n    return {i}\n")

    queries = []

    class Session:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def run(self, query, **params):
            queries.append((query, params))

    class Driver:
        def session(self): return Session()

    monkeypatch.setattr(engine, "driver", Driver())
    monkeypatch.setattr(engine, "get_repository_path", lambda _id: str(repo))

    analysis = engine.analyze_repository(RID)
    result = engine.store_dependency_graph(RID, analysis)

    assert result["status"] == "success"
    assert result["total_files"] == 33 and result["total_symbols"] >= 31
    # one call per kind of write, not one per file / symbol
    assert len(queries) < 15
    rows = [len(p["rows"]) for _, p in queries if "rows" in p]
    assert max(rows) >= 30


def test_status_recovers_after_a_server_restart(monkeypatch):
    monkeypatch.setattr(neo4j_service, "is_configured", lambda: True)
    monkeypatch.setattr(neo4j_service, "verify_connection", lambda: True)
    graph_sync._status.pop("restarted", None)

    # Neo4j already holds the graph -> reported ready, no new sync.
    monkeypatch.setattr(neo4j_service, "graph_counts", lambda rid: {"files": 10, "symbols": 5, "imports": 2})
    started = []
    monkeypatch.setattr(graph_sync, "_start_background_sync", lambda rid: started.append(rid))
    assert graph_sync.get_status("restarted")["state"] == "ready"
    assert started == []

    # Nothing stored and no record -> a sync is started instead of waiting forever.
    graph_sync._status.pop("restarted", None)
    monkeypatch.setattr(neo4j_service, "graph_counts", lambda rid: None)
    assert graph_sync.get_status("restarted")["state"] == "running"
    assert started == ["restarted"]
