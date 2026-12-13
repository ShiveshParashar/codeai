import json

import pytest
from fastapi.testclient import TestClient

from app.services import tour_service as tour

RID = "0f8fad5b-d9cb-469f-a165-70867728950e"

PATHS = [
    "app/main.py", "app/routes/users.py", "app/services/billing.py", "app/services/mailer.py",
    "app/models/user.py", "app/db.py", "app/config.py", "app/utils.py", "tests/test_main.py",
]


def file_node(path):
    return {"id": f"file:{path}", "label": path.split("/")[-1], "group": "File", "type": "file", "path": path}


def fn_node(path, name, start, end):
    return {"id": f"fn:{path}:{name}", "label": name, "group": "Symbol", "type": "function", "path": path,
            "title": f"{name}\nType: function\nFile: {path}\nLines: {start}-{end}"}


def imports(a, b):
    return {"from": f"file:{a}", "to": f"file:{b}", "label": "IMPORTS"}


GRAPH = {
    "nodes": [file_node(p) for p in PATHS] + [
        fn_node("app/main.py", "start", 3, 12),
        fn_node("app/routes/users.py", "list_users", 5, 20),
        fn_node("app/services/billing.py", "charge", 10, 40),
    ],
    "edges": [
        imports("app/main.py", "app/routes/users.py"),
        imports("app/main.py", "app/config.py"),
        imports("app/routes/users.py", "app/services/billing.py"),
        imports("app/routes/users.py", "app/models/user.py"),
        imports("app/services/billing.py", "app/models/user.py"),
        imports("app/services/billing.py", "app/services/mailer.py"),
        imports("app/services/billing.py", "app/utils.py"),
        imports("app/models/user.py", "app/db.py"),
        imports("tests/test_main.py", "app/main.py"),
        {"from": "file:app/main.py", "to": "fn:app/main.py:start", "label": "DEFINES"},
        {"from": "file:app/routes/users.py", "to": "fn:app/routes/users.py:list_users", "label": "DEFINES"},
        {"from": "file:app/services/billing.py", "to": "fn:app/services/billing.py:charge", "label": "DEFINES"},
    ],
}


@pytest.fixture
def fake_repo(tmp_path, monkeypatch):
    (tmp_path / "app").mkdir()
    (tmp_path / "app" / "main.py").write_text("def start():\n    pass\n")
    monkeypatch.setattr("app.dashboard.dependency_graph_service.load_full_graph", lambda _id: GRAPH)
    monkeypatch.setattr("app.services.repository_service.get_repository_path", lambda _id: str(tmp_path))
    monkeypatch.setattr("app.services.repo_profile_service.ensure_profile",
                        lambda _id: {"entry_points": ["app/main.py"], "files": PATHS})
    tour.invalidate_tour()
    return tmp_path


# ---------- choosing stops

def test_tour_starts_at_the_entry_point_and_follows_the_layers():
    stops = tour.choose_stops(GRAPH, {"app/main.py"})
    paths = [s["path"] for s in stops]
    roles = [s["role"] for s in stops]

    assert paths[0] == "app/main.py" and roles[0] == "entry"
    assert tour.MIN_STOPS <= len(stops) <= tour.MAX_STOPS
    assert "tests/test_main.py" not in paths                       # tests never get a stop
    # layers appear in reading order: entry, routing, core, data, ...
    order = [tour.ROLE_ORDER.index(r) for r in roles]
    assert order == sorted(order)
    assert paths.index("app/routes/users.py") < paths.index("app/services/billing.py") < paths.index("app/models/user.py")


def test_stops_carry_real_symbol_lines_and_relations():
    stops = {s["path"]: s for s in tour.choose_stops(GRAPH, {"app/main.py"})}
    billing = stops["app/services/billing.py"]
    assert billing["symbols"] == [{"name": "charge", "type": "function", "start": 10, "end": 40}]
    assert billing["imported_by"] == ["app/routes/users.py"]
    assert "app/models/user.py" in billing["imports"]


def test_no_declared_entry_point_falls_back_to_a_root_file():
    stops = tour.choose_stops({"nodes": [n for n in GRAPH["nodes"] if n["path"] != "app/main.py" or n["type"] != "file"],
                               "edges": GRAPH["edges"]}, set())
    assert stops[0]["role"] == "entry"
    assert not stops[0]["imported_by"]


def test_tiny_repository_gets_a_shorter_tour():
    small = {"nodes": [file_node("a.py"), file_node("b.py")], "edges": [imports("a.py", "b.py")]}
    stops = tour.choose_stops(small, set())
    assert [s["path"] for s in stops] == ["a.py", "b.py"]


def test_repository_without_source_files_is_reported():
    with pytest.raises(tour.TourError):
        tour.choose_stops({"nodes": [file_node("README.md")], "edges": []}, set())


# ---------- text

def test_rule_based_text_cites_real_lines():
    stop = {"path": "app/main.py", "role": "entry", "imports": ["app/routes/users.py"], "imported_by": [],
            "symbols": [{"name": "start", "type": "function", "start": 3, "end": 12}]}
    text = tour.rule_based_text(stop)
    assert text.startswith("This is where the app starts.")
    assert "`app/main.py:3`" in text and "users.py" in text


def test_citation_check_rejects_unknown_files():
    known = {"app/main.py"}
    assert tour._citations_are_real("See `app/main.py:3`.", known)
    assert not tour._citations_are_real("See `app/ghost.py:9`.", known)
    assert tour._citations_are_real("No citations at all.", known)


# ---------- full tour

def test_generated_tour_has_stops_graph_and_citations(fake_repo, monkeypatch):
    monkeypatch.setattr(tour, "ai_explanations", lambda *a, **k: None)
    result = tour.generate_tour(RID)

    assert result["source"] == "rule-based"
    assert result["stops"][0]["number"] == 1 and result["stops"][0]["path"] == "app/main.py"
    assert all(s["text"] and s["citations"] for s in result["stops"])
    stop_nodes = [n for n in result["graph"]["nodes"] if n["tour"] == "stop"]
    assert len(stop_nodes) == len(result["stops"]) and stop_nodes[0]["label"] == "1. main.py"
    ids = {n["id"] for n in result["graph"]["nodes"]}
    assert all(s["id"] in ids for s in result["stops"])
    assert all(e["from"] in ids and e["to"] in ids for e in result["graph"]["edges"])


def test_ai_text_is_used_only_when_its_citations_are_real(fake_repo, monkeypatch):
    def fake(stops, name, root):
        return {
            1: {"title": "Where it starts", "text": "The app boots in `app/main.py:3`."},
            2: {"title": "Made up", "text": "Look at `app/ghost.py:9`."},
        }
    monkeypatch.setattr(tour, "ai_explanations", fake)
    result = tour.generate_tour(RID)

    assert result["stops"][0]["title"] == "Where it starts"
    assert result["stops"][1]["title"] == tour.ROLE_LABEL[result["stops"][1]["role"]]   # rejected, rule-based text
    assert "ghost" not in result["stops"][1]["text"]
    assert result["source"] == "ai+rules"


def test_ai_output_is_parsed_from_json_even_in_a_code_fence(monkeypatch, tmp_path):
    reply = '```json\n{"stops": [{"index": 1, "title": "Start", "text": "Hello."}]}\n```'
    monkeypatch.setattr("app.services.llm_service._chat_completion", lambda *a, **k: reply)
    stops = tour.choose_stops(GRAPH, {"app/main.py"})
    assert tour.ai_explanations(stops, "demo", tmp_path) == {1: {"title": "Start", "text": "Hello."}}

    monkeypatch.setattr("app.services.llm_service._chat_completion", lambda *a, **k: "not json")
    assert tour.ai_explanations(stops, "demo", tmp_path) is None


def test_slow_ai_does_not_hold_up_the_tour(fake_repo, monkeypatch):
    import time

    monkeypatch.setattr(tour, "AI_TOUR_WAIT_SECONDS", 0.2)
    monkeypatch.setattr(tour, "ai_explanations", lambda *a, **k: time.sleep(2) or {1: {"title": "x", "text": "late"}})
    started = time.monotonic()
    result = tour.generate_tour(RID)
    assert time.monotonic() - started < 1.5 and result["source"] == "rule-based"


def test_tour_is_cached_until_refreshed(fake_repo, monkeypatch):
    calls = []
    monkeypatch.setattr(tour, "ai_explanations", lambda *a, **k: calls.append(1))
    tour.generate_tour(RID); tour.generate_tour(RID)
    assert len(calls) == 1
    tour.generate_tour(RID, refresh=True)
    assert len(calls) == 2


def test_endpoint_validates_and_reports_errors(fake_repo, monkeypatch):
    from app.main import app

    client = TestClient(app)
    assert client.post("/api/tour/generate", json={}).status_code == 422

    def boom(*a, **k):
        raise tour.TourError("no source")

    monkeypatch.setattr(tour, "generate_tour", boom)
    reply = client.post("/api/tour/generate", json={"repo_id": RID})
    assert reply.status_code == 400 and reply.json()["detail"] == "no source"


def test_root_script_that_wires_the_app_beats_a_cli_module():
    graph = {
        "nodes": [file_node("microblog.py"), file_node("app/__init__.py"), file_node("app/cli.py"),
                  file_node("app/models.py"), file_node("app/routes.py"),
                  fn_node("app/__init__.py", "create_app", 1, 30)],
        "edges": [
            imports("microblog.py", "app/__init__.py"),
            imports("app/__init__.py", "app/routes.py"),
            imports("app/routes.py", "app/models.py"),
            imports("app/cli.py", "app/models.py"),
            {"from": "file:app/__init__.py", "to": "fn:app/__init__.py:create_app", "label": "DEFINES"},
        ],
    }
    stops = tour.choose_stops(graph, set())
    assert stops[0]["path"] == "microblog.py" and stops[0]["role"] == "entry"
    assert "app/__init__.py" in [s["path"] for s in stops]       # code-bearing __init__ is kept


def test_empty_init_files_are_not_stops():
    graph = {"nodes": [file_node("main.py"), file_node("pkg/__init__.py"), file_node("pkg/a.py")],
             "edges": [imports("main.py", "pkg/a.py"), imports("pkg/a.py", "pkg/__init__.py")]}
    assert "pkg/__init__.py" not in [s["path"] for s in tour.choose_stops(graph, set())]


def test_root_level_test_modules_never_become_stops():
    graph = {"nodes": [file_node("tests.py"), file_node("run.py"), file_node("lib.py")],
             "edges": [imports("tests.py", "lib.py"), imports("tests.py", "run.py"), imports("run.py", "lib.py")]}
    paths = [s["path"] for s in tour.choose_stops(graph, set())]
    assert "tests.py" not in paths and paths[0] == "run.py"


def test_app_factory_is_the_second_stop():
    graph = {
        "nodes": [file_node("run.py"), file_node("app/__init__.py"), file_node("app/routes.py"),
                  file_node("app/models.py"), file_node("config.py"), file_node("app/utils.py"),
                  fn_node("app/__init__.py", "create_app", 1, 20)],
        "edges": [imports("run.py", "app/__init__.py"), imports("app/__init__.py", "app/routes.py"),
                  imports("app/__init__.py", "config.py"), imports("app/routes.py", "app/models.py"),
                  imports("app/routes.py", "app/utils.py"),
                  {"from": "file:app/__init__.py", "to": "fn:app/__init__.py:create_app", "label": "DEFINES"}],
    }
    stops = tour.choose_stops(graph, set())
    assert [s["path"] for s in stops][:3] == ["run.py", "app/__init__.py", "app/routes.py"]
    assert stops[1]["role"] == "setup"


def test_generic_file_names_are_shown_with_their_folder():
    assert tour.display_name("app/__init__.py") == "app/__init__.py"
    assert tour.display_name("web/src/index.ts") == "src/index.ts"
    assert tour.display_name("app/billing.py") == "billing.py"
    assert tour.display_name("__init__.py") == "__init__.py"


def test_explanation_must_belong_to_its_stop():
    stop = {"path": "app/api/users.py", "imports": ["app/models.py"], "imported_by": ["app/main.py"],
            "symbols": [{"name": "create_user", "type": "function", "start": 46, "end": 60}]}
    assert tour.text_fits_stop("`create_user` (`app/api/users.py:46`) adds a user.", stop)
    assert tour.text_fits_stop("It saves through `app/models.py:3`, see users.py.", stop)
    # a real file, but another stop's: the explanation was attached to the wrong stop
    assert not tour.text_fits_stop("The LoginForm class (`app/auth/forms.py:10`) defines the fields.", stop)
    # cites nothing wrong but never talks about this stop
    assert not tour.text_fits_stop("This defines the fields required for login.", stop)
