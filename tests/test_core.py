import ast

from app.services.code_parser import parse_python_file
from app.intelligence.dependency_engine import analyze_python_file
from app.services.repository_service import validate_github_url
from app.analysis.bug_investigator import extract_stack_frames
from app.services.chunking_service import chunk_generic_file


def test_validate_github_url_accepts_https_github():
    assert validate_github_url("https://github.com/octocat/Hello-World/") == "https://github.com/octocat/Hello-World"


def test_validate_github_url_rejects_invalid_host():
    try:
        validate_github_url("https://example.com/octocat/Hello-World")
        assert False, "Expected invalid URL to raise"
    except ValueError:
        assert True


def test_python_parser_extracts_function_and_class():
    source = """
class Example:
    def run(self):
        return 1

def helper():
    return Example().run()
"""
    symbols = parse_python_file("example.py", source)

    names = {symbol["name"] for symbol in symbols}
    assert "Example" in names
    assert "Example.run" in names
    assert "run" not in names
    assert "helper" in names


def test_dependency_parser_extracts_local_call_and_import():
    source = """
from app.services import helper

def caller():
    return helper.run()
"""
    result = analyze_python_file("app/main.py", source)

    assert any(symbol["name"] == "caller" for symbol in result["symbols"])
    assert any(call["target_name"] == "run" for call in result["calls"])
    assert any(item["module"] == "app.services" for item in result["imports"])


def test_stack_frame_extraction():
    trace = 'Traceback (most recent call last):\n  File "/repo/app/main.py", line 42, in run\nValueError: failed'
    frames = extract_stack_frames(trace)

    assert frames == [{
        "file": "/repo/app/main.py",
        "line": 42,
        "function": "run"
    }]


def test_generic_source_chunking():
    source = "\n".join(f"console.log({index})" for index in range(100))
    chunks = chunk_generic_file("app/index.js", source)

    assert chunks
    assert chunks[0]["file_path"] == "app/index.js"
    assert chunks[0]["symbol_type"] == "module"
    assert chunks[0]["start_line"] == 1


def test_async_python_function_mode():
    symbols = parse_python_file(
        "app/auth.py",
        "async def login(user):\n    return await verify(user)"
    )

    assert symbols[0]["execution_mode"] == "async"
    assert symbols[0]["type"] == "async_function"


def test_javascript_async_function_mode():
    from app.intelligence.cross_language_analyzer import (
        analyze_cross_language_file,
    )

    result = analyze_cross_language_file(
        "src/auth.js",
        "export async function login(user) { return await verify(user) }",
    )

    assert result["symbols"]
    assert result["symbols"][0]["execution_mode"] == "async"
    assert result["symbols"][0]["language"] == "javascript"


def test_javascript_stack_frame_extraction():
    trace = "Error: failed\n    at handler (/repo/app/routes.js:42:12)"
    frames = extract_stack_frames(trace)

    assert frames[0]["file"] == "/repo/app/routes.js"
    assert frames[0]["line"] == 42
    assert frames[0]["function"] == "handler"


def test_repository_function_inventory_filters_class_methods(tmp_path, monkeypatch):
    from app.agent.tools import get_repository_function_inventory

    monkeypatch.setattr(
        "app.agent.tools.get_repository_path",
        lambda repository_id: str(tmp_path),
    )
    monkeypatch.setattr(
        "app.intelligence.dependency_engine.get_repository_path",
        lambda repository_id: str(tmp_path),
    )

    (tmp_path / "main.py").write_text(
        "def sync_handler():\n    return 1\n\nasync def async_handler():\n    return 2\n"
    )

    inventory = get_repository_function_inventory("00000000-0000-0000-0000-000000000000")

    assert inventory["total_functions"] == 2
    assert inventory["execution_mode_counts"] == {"async": 1, "sync": 1}


def test_proposed_change_reports_affected_files(tmp_path, monkeypatch):
    from app.intelligence.proposed_change_analyzer import analyze_proposed_change

    monkeypatch.setattr(
        "app.intelligence.dependency_engine.get_repository_path",
        lambda repository_id: str(tmp_path),
    )

    (tmp_path / "auth.py").write_text(
        "async def login(user):\n    return user\n"
    )
    (tmp_path / "routes.py").write_text(
        "import auth\n\ndef route():\n    return auth.login('u')\n"
    )

    result = analyze_proposed_change(
        "00000000-0000-0000-0000-000000000000",
        symbol_name="login",
        change_description="Make login async",
    )

    assert result["target"] == "login"
    assert result["affected_files"] == ["routes.py"]


def test_load_stream_data_change_reports_src_and_callers(tmp_path, monkeypatch):
    from app.intelligence.proposed_change_analyzer import analyze_proposed_change

    monkeypatch.setattr(
        "app.intelligence.dependency_engine.get_repository_path",
        lambda repository_id: str(tmp_path),
    )

    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "data.py").write_text(
        "def load_stream_data():\n    return [1, 2, 3]\n"
    )
    (tmp_path / "src" / "models.py").write_text(
        "from src.data import load_stream_data\n\ndef build_features():\n    return load_stream_data()\n"
    )

    result = analyze_proposed_change(
        "00000000-0000-0000-0000-000000000000",
        change_description='{"path":"src/data.py"} what will happen if we change load_stream_data',
    )

    assert result["target"] == "load_stream_data"
    assert result["file_hint"] == "src/data.py"
    assert "src/models.py" in result["affected_files"]


def test_dashboard_basename_resolves_to_app_dashboard(tmp_path, monkeypatch):
    from app.agent.tools import read_repository_file

    monkeypatch.setattr(
        "app.agent.tools.get_repository_path",
        lambda repository_id: str(tmp_path),
    )

    (tmp_path / "app").mkdir()
    (tmp_path / "app" / "dashboard.py").write_text("def load_artifacts():\n    return True\n")

    resolved = read_repository_file(
        "00000000-0000-0000-0000-000000000000",
        "dashboard.py",
    )

    assert resolved["file_path"] == "app/dashboard.py"


def test_load_artifacts_change_reports_dashboard_file(tmp_path, monkeypatch):
    from app.intelligence.proposed_change_analyzer import analyze_proposed_change

    monkeypatch.setattr(
        "app.intelligence.dependency_engine.get_repository_path",
        lambda repository_id: str(tmp_path),
    )

    (tmp_path / "app").mkdir()
    (tmp_path / "app" / "dashboard.py").write_text(
        "def load_artifacts():\n    return True\n\nvalue = load_artifacts()\n"
    )

    result = analyze_proposed_change(
        "00000000-0000-0000-0000-000000000000",
        change_description="what will happen if we change load_artifacts in dashboard.py",
    )

    assert result["target"] == "load_artifacts"
    assert result["file_hint"] == "app/dashboard.py"


def test_downgrade_function_question_is_pre_routed():
    from app.agent.tool_selector import select_tools

    plan = select_tools(
        "downgrade function _downgrade in the repo"
    )

    assert "proposed_change" in plan["tools"]
    assert "impact" in plan["tools"]
    assert "dependencies" in plan["tools"]


def test_change_effect_question_is_pre_routed():
    from app.agent.tool_selector import select_tools

    plan = select_tools(
        "what if load_stream_data function we change it what file it will effect"
    )

    assert "proposed_change" in plan["tools"]
    assert "dependencies" in plan["tools"]


def test_load_stream_data_resolves_in_dashboard_by_basename(tmp_path, monkeypatch):
    from app.intelligence.proposed_change_analyzer import analyze_proposed_change

    monkeypatch.setattr(
        "app.intelligence.dependency_engine.get_repository_path",
        lambda repository_id: str(tmp_path),
    )

    (tmp_path / "app").mkdir()
    (tmp_path / "app" / "dashboard.py").write_text(
        "def load_stream_data():\n    return None\n\nvalue = load_stream_data()\n"
    )

    result = analyze_proposed_change(
        "00000000-0000-0000-0000-000000000000",
        change_description="what if we change load_stream_data in dashboard.py",
    )

    assert result["target"] == "load_stream_data"
    assert result["file_hint"] == "app/dashboard.py"


def test_reader_resolves_nested_file_by_basename(tmp_path, monkeypatch):
    from app.agent.tools import read_repository_file

    monkeypatch.setattr(
        "app.agent.tools.get_repository_path",
        lambda repository_id: str(tmp_path),
    )

    (tmp_path / "src" / "features").mkdir(parents=True)
    (tmp_path / "src" / "features" / "model.py").write_text("def train():\n    return True\n")

    result = read_repository_file(
        "00000000-0000-0000-0000-000000000000",
        "model.py",
    )

    assert result["file_path"] == "src/features/model.py"


def test_reader_reports_ambiguous_basename(tmp_path, monkeypatch):
    from app.agent.tools import read_repository_file

    monkeypatch.setattr(
        "app.agent.tools.get_repository_path",
        lambda repository_id: str(tmp_path),
    )

    (tmp_path / "src").mkdir()
    (tmp_path / "tests").mkdir()
    (tmp_path / "src" / "config.py").write_text("A = 1\n")
    (tmp_path / "tests" / "config.py").write_text("A = 2\n")

    try:
        read_repository_file(
            "00000000-0000-0000-0000-000000000000",
            "config.py",
        )
        assert False, "Expected ambiguous file name to be rejected"
    except ValueError as exc:
        assert "Ambiguous file name" in str(exc)


def test_health_exact_symbol_is_inspected(tmp_path, monkeypatch):
    from app.agent.tool_executor import execute_selected_tools

    monkeypatch.setattr(
        "app.intelligence.dependency_engine.get_repository_path",
        lambda repository_id: str(tmp_path),
    )
    monkeypatch.setattr(
        "app.agent.tools.get_repository_path",
        lambda repository_id: str(tmp_path),
    )

    (tmp_path / "test").mkdir()
    (tmp_path / "test" / "test_api.py").write_text(
        "def test_health():\n"
        "    response = client.get('/health')\n"
        "    assert response.status_code == 200\n"
    )

    result = execute_selected_tools(
        repository_id="00000000-0000-0000-0000-000000000000",
        plan={"tools": ["search"]},
        question="What does test_health verify?",
    )

    assert result["exact_symbol_matches"][0]["symbol_name"] == "test_health"
    assert result["exact_symbol_matches"][0]["file_path"] == "test/test_api.py"
    assert result["inspected_files"][0]["file_path"] == "test/test_api.py"
    assert "response.status_code" in result["inspected_files"][0]["content"]


def test_toy_df_exact_symbol_is_inspected(tmp_path, monkeypatch):
    from app.agent.tool_executor import execute_selected_tools

    monkeypatch.setattr(
        "app.intelligence.dependency_engine.get_repository_path",
        lambda repository_id: str(tmp_path),
    )
    monkeypatch.setattr(
        "app.agent.tools.get_repository_path",
        lambda repository_id: str(tmp_path),
    )

    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_data.py").write_text(
        "def _toy_df(n=100):\n    return n\n\nvalue = _toy_df()\n"
    )

    result = execute_selected_tools(
        repository_id="00000000-0000-0000-0000-000000000000",
        plan={"tools": ["proposed_change"]},
        question="what if function _toy_df we change it what file it will effect give me the list",
    )

    assert result["proposed_change"]["target"] == "_toy_df"
    assert result["exact_symbol_matches"][0]["file_path"] == "tests/test_data.py"
    assert result["inspected_files"][0]["file_path"] == "tests/test_data.py"
