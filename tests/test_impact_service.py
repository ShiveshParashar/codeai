import pytest
from fastapi.testclient import TestClient

from app.services import impact_service as impact

RID = "0f8fad5b-d9cb-469f-a165-70867728950e"


def file_node(path):
    return {"id": f"file:{path}", "label": path.split("/")[-1], "group": "File", "type": "file", "path": path}


GRAPH = {
    "nodes": [
        file_node("core.py"), file_node("api.py"), file_node("main.py"), file_node("tests/test_core.py"),
        {"id": "fn:core", "label": "core", "group": "Symbol", "type": "function", "path": "core.py",
         "title": "core\nType: function\nFile: core.py\nLines: 1-2"},
        {"id": "fn:api", "label": "api", "group": "Symbol", "type": "function", "path": "api.py",
         "title": "api\nType: function\nFile: api.py\nLines: 1-2"},
    ],
    "edges": [
        {"from": "file:api.py", "to": "file:core.py", "label": "IMPORTS"},
        {"from": "file:main.py", "to": "file:api.py", "label": "IMPORTS"},
        {"from": "file:tests/test_core.py", "to": "file:core.py", "label": "IMPORTS"},
        {"from": "file:core.py", "to": "fn:core", "label": "DEFINES"},
        {"from": "file:api.py", "to": "fn:api", "label": "DEFINES"},
        {"from": "fn:api", "to": "fn:core", "label": "CALLS"},
    ],
}

PATCH = "@@ -1,2 +1,2 @@\n def core():\n-    return 1\n+    return 2\n"
CHANGE = {
    "kind": "pull_request", "title": "Speed up core", "base_label": "main", "head_label": "fast", "head_sha": "abc",
    "files": [{"path": "core.py", "status": "modified", "additions": 1, "deletions": 1, "patch": PATCH}],
}


@pytest.fixture
def fake_repo(tmp_path, monkeypatch):
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_other.py").write_text("from core import core\n\ndef test_it():\n    assert core()\n")
    monkeypatch.setattr("app.dashboard.dependency_graph_service.load_full_graph", lambda _id: GRAPH)
    monkeypatch.setattr("app.services.repository_service.get_repository_path", lambda _id: str(tmp_path))
    monkeypatch.setattr(
        "app.services.repo_profile_service.ensure_profile",
        lambda _id: {"entry_points": ["main.py"], "files": ["tests/test_other.py", "tests/test_core.py"]},
    )
    monkeypatch.setattr(impact, "fetch_head_source", lambda *a, **k: "def core():\n    return 2\n")


# ---------- parsing

def test_parse_pr_url():
    assert impact.parse_pr_url("https://github.com/acme/app/pull/42/files") == ("acme", "app", 42)
    for bad in ["", "https://github.com/acme/app", "https://example.com/acme/app/pull/1"]:
        with pytest.raises(impact.ImpactError):
            impact.parse_pr_url(bad)


def test_changed_lines_from_patch():
    patch = "@@ -10,4 +10,5 @@\n a\n-b\n+c\n+d\n e\n@@ -30,2 +31,2 @@\n x\n-y\n"
    assert impact.changed_lines(patch) == {11, 12, 32}
    assert impact.changed_lines(None) == set()


def test_innermost_symbol_prefers_method_over_class():
    symbols = [
        {"id": "C", "name": "C", "start_line": 1, "end_line": 20},
        {"id": "C.m", "name": "m", "start_line": 5, "end_line": 9},
    ]
    assert [s["id"] for s in impact.innermost_symbols(symbols, {6})] == ["C.m"]
    assert [s["id"] for s in impact.innermost_symbols(symbols, {2})] == ["C"]
    assert impact.innermost_symbols(symbols, {50}) == []


# ---------- analysis

def test_blast_radius_of_a_change(fake_repo):
    result = impact.analyze_changes(RID, CHANGE, "acme", "app")

    assert result["changed_functions"] == [{"name": "core", "path": "core.py"}]
    by_path = {f["path"]: f for f in result["impacted_files"]}
    assert by_path["api.py"]["distance"] == 1
    assert by_path["main.py"]["distance"] == 2 and by_path["main.py"]["entry_point"]
    assert by_path["tests/test_core.py"]["test"]
    assert result["entry_points"] == ["main.py"]
    # one test imports core.py; another only mentions core() by name
    assert result["tests"] == ["tests/test_core.py", "tests/test_other.py"]
    assert result["stats"]["impacted_files"] == 3 and result["stats"]["direct_dependents"] == 2

    impact_by_id = {n["id"]: n["impact"] for n in result["graph"]["nodes"]}
    assert impact_by_id["file:core.py"] == "changed" and impact_by_id["fn:core"] == "changed"
    assert impact_by_id["file:api.py"] == "impacted" and impact_by_id["fn:api"] == "impacted"
    labels = {(e["from"], e["to"], e["label"]) for e in result["graph"]["edges"]}
    assert ("file:api.py", "file:core.py", "IMPORTS") in labels
    assert ("fn:api", "fn:core", "CALLS") in labels


def test_rule_based_summary_reads_like_the_example(fake_repo):
    summary = impact.analyze_changes(RID, CHANGE, "acme", "app")["summary"]
    assert summary.startswith("This change touches core.py:core().")
    assert "3 files depend on it (2 directly), including 1 entry point." in summary
    assert "2 test files reference it." in summary


def test_change_with_no_dependents_or_tests(fake_repo, monkeypatch):
    monkeypatch.setattr(impact, "fetch_head_source", lambda *a, **k: "def lonely():\n    pass\n")
    change = {**CHANGE, "files": [{"path": "brand_new.py", "status": "added", "additions": 2, "deletions": 0,
                                   "patch": "@@ -0,0 +1,2 @@\n+def lonely():\n+    pass\n"}]}
    result = impact.analyze_changes(RID, change, "acme", "app")
    assert result["stats"]["files_not_in_graph"] == 1
    assert result["summary"].endswith("No other files depend on it. No tests reference it.")
    ids = {n["id"]: n["impact"] for n in result["graph"]["nodes"]}
    assert ids["new:brand_new.py"] == "changed"        # drawn even though it is not in the clone


def test_function_level_callers_become_impacted(fake_repo, monkeypatch):
    graph = {**GRAPH, "edges": [e for e in GRAPH["edges"] if e["label"] != "IMPORTS"]}
    monkeypatch.setattr("app.dashboard.dependency_graph_service.load_full_graph", lambda _id: graph)
    result = impact.analyze_changes(RID, CHANGE, "acme", "app")
    assert [f["name"] for f in result["impacted_functions"]] == ["api"]
    assert [f["path"] for f in result["impacted_files"]] == ["api.py"]


# ---------- orchestration + errors

def test_ai_summary_used_when_available_and_falls_back(fake_repo, monkeypatch):
    monkeypatch.setattr(impact, "origin_of", lambda path: ("acme", "app"))
    monkeypatch.setattr(impact, "fetch_pull_request", lambda *a, **k: CHANGE)

    monkeypatch.setattr(impact, "ai_summary", lambda result: "AI says hello.")
    data = impact.analyze(RID, pr_url="https://github.com/acme/app/pull/7")
    assert (data["summary"], data["summary_source"]) == ("AI says hello.", "ai")

    monkeypatch.setattr(impact, "ai_summary", lambda result: None)
    data = impact.analyze(RID, pr_url="https://github.com/acme/app/pull/7")
    assert data["summary_source"] == "rule-based" and data["summary"].startswith("This change touches")


def test_pr_from_another_repository_is_rejected(fake_repo, monkeypatch):
    monkeypatch.setattr(impact, "origin_of", lambda path: ("acme", "app"))
    with pytest.raises(impact.ImpactError, match="Connect other/thing first"):
        impact.analyze(RID, pr_url="https://github.com/other/thing/pull/1")


def test_comparison_needs_a_head(fake_repo, monkeypatch):
    monkeypatch.setattr(impact, "origin_of", lambda path: ("acme", "app"))
    with pytest.raises(impact.ImpactError, match="head branch or commit"):
        impact.analyze(RID, base="main", head="")


def test_github_errors_become_friendly_messages(monkeypatch):
    class Response:
        def __init__(self, status, headers=None):
            self.status_code, self.headers = status, headers or {}

    for response, expected in [
        (Response(404), "private"),
        (Response(403, {"X-RateLimit-Remaining": "0"}), "rate limit"),
        (Response(401), "access token"),
    ]:
        monkeypatch.setattr(impact.requests, "get", lambda *a, _r=response, **k: _r)
        with pytest.raises(impact.ImpactError, match=expected):
            impact._get_json("https://api.github.com/x", None)


def test_endpoint_validates_and_reports_errors(fake_repo, monkeypatch):
    from app.main import app

    client = TestClient(app)
    assert client.post("/api/impact/analyze", json={}).status_code == 422

    def boom(*a, **k):
        raise impact.ImpactError("nope")

    monkeypatch.setattr(impact, "analyze", boom)
    reply = client.post("/api/impact/analyze", json={"repo_id": RID, "pr_url": "x"})
    assert reply.status_code == 400 and reply.json()["detail"] == "nope"


def test_graph_keeps_connected_changed_files_and_drops_noise(fake_repo, monkeypatch):
    noise = [file_node(f"docs/n{i}.md") for i in range(40)]
    graph = {"nodes": GRAPH["nodes"] + noise, "edges": GRAPH["edges"]}
    monkeypatch.setattr("app.dashboard.dependency_graph_service.load_full_graph", lambda _id: graph)
    files = CHANGE["files"] + [
        {"path": n["path"], "status": "modified", "additions": 1, "deletions": 0, "patch": "@@ -1 +1 @@\n+x\n"}
        for n in noise
    ]
    result = impact.analyze_changes(RID, {**CHANGE, "files": files}, "acme", "app")

    drawn = {n["path"] for n in result["graph"]["nodes"] if n["impact"] == "changed" and n["type"] == "file"}
    assert "core.py" in drawn and len(drawn) == impact.MAX_GRAPH_CHANGED_FILES
    assert result["graph"]["note"].startswith("Showing 15 of 41 changed files")
    assert result["stats"]["changed_files"] == 41        # the statistics still count every file


def test_slow_ai_summary_does_not_hold_up_the_result(fake_repo, monkeypatch):
    import time

    monkeypatch.setattr(impact, "origin_of", lambda path: ("acme", "app"))
    monkeypatch.setattr(impact, "fetch_pull_request", lambda *a, **k: CHANGE)
    monkeypatch.setattr(impact, "AI_SUMMARY_WAIT_SECONDS", 0.2)
    monkeypatch.setattr(impact, "ai_summary", lambda result: time.sleep(2) or "too late")

    started = time.monotonic()
    data = impact.analyze(RID, pr_url="https://github.com/acme/app/pull/7")
    assert time.monotonic() - started < 1.5
    assert data["summary_source"] == "rule-based"
