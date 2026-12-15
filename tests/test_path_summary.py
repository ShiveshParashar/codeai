from pathlib import Path

from app.services.agent_service import _find_mentioned_dirs, classify_question
from app.services.agent_tools import TOOLS, RepoTools
from app.services.path_summary import directories_of, summarize_path

FILES = [
    "README.md",
    "pkg/__init__.py",
    "pkg/core.py",
    "pkg/util.py",
    "pkg/sub/deep.py",
    "web/app.js",
    "web/lib.js",
    "tests/test_core.py",
]


def _make_repo(tmp_path: Path) -> Path:
    (tmp_path / "pkg" / "sub").mkdir(parents=True)
    (tmp_path / "web").mkdir()
    (tmp_path / "tests").mkdir()
    (tmp_path / "README.md").write_text("# Demo\n")
    (tmp_path / "pkg" / "__init__.py").write_text("")
    (tmp_path / "pkg" / "core.py").write_text('"""Core business logic."""\nfrom pkg import util\n\nclass Engine:\n    pass\n\ndef run():\n    return util.helper()\n')
    (tmp_path / "pkg" / "util.py").write_text("def helper():\n    return 1\n")
    (tmp_path / "pkg" / "sub" / "deep.py").write_text("def deep():\n    pass\n")
    (tmp_path / "web" / "app.js").write_text("// Entry point of the web client\nimport { lib } from './lib'\nexport function start() {}\n")
    (tmp_path / "web" / "lib.js").write_text("export const lib = () => 1\n")
    (tmp_path / "tests" / "test_core.py").write_text("def test_run():\n    pass\n")
    return tmp_path


def test_directories_of_lists_all_parents():
    assert directories_of(FILES) == {"pkg", "pkg/sub", "web", "tests"}


def test_summarize_folder_lists_purpose_and_symbols(tmp_path):
    root = _make_repo(tmp_path)
    text = summarize_path(root, FILES, "pkg")
    assert "FOLDER SUMMARY pkg: 4 files" in text
    assert "pkg/core.py: Core business logic." in text
    assert "Engine" in text and "run()" in text
    assert "sub/ (1)" in text


def test_summarize_js_folder_reads_comment_and_exports(tmp_path):
    root = _make_repo(tmp_path)
    text = summarize_path(root, FILES, "web")
    assert "Entry point of the web client" in text
    assert "start" in text


def test_summarize_single_file_and_missing_path(tmp_path):
    root = _make_repo(tmp_path)
    assert "Core business logic" in summarize_path(root, FILES, "pkg/core.py")
    assert summarize_path(root, FILES, "nope").startswith("No folder or file named")


def test_find_mentioned_dirs_by_path_and_name():
    profile = {"files": FILES}
    assert _find_mentioned_dirs("what does the pkg/sub folder do?", profile) == ["pkg/sub"]
    assert _find_mentioned_dirs("what does the web folder do?", profile) == ["web"]
    assert _find_mentioned_dirs("how do I log in?", profile) == []


def test_classify_folder_question_is_path_intent():
    profile = {"files": FILES}
    assert classify_question("what does the web folder do?", profile) == "path"
    # a named file still wins, and relation words keep the relations intent
    assert classify_question("explain core.py", profile) == "file"
    assert classify_question("who calls run in the pkg folder", profile) == "relations"


def test_new_tools_are_registered():
    names = {t["function"]["name"] for t in TOOLS}
    assert {"summarize_path", "file_dependencies"} <= names


def _tools(tmp_path, monkeypatch):
    root = _make_repo(tmp_path)
    monkeypatch.setattr("app.services.repository_service.get_repository_path", lambda _id: str(root))
    monkeypatch.setattr("app.services.repo_profile_service.ensure_profile", lambda _id: {"files": FILES})
    return RepoTools("r1")


def test_tool_summarize_path_records_source(tmp_path, monkeypatch):
    tools = _tools(tmp_path, monkeypatch)
    out = tools.run("summarize_path", {"path": "pkg"})
    assert "Core business logic" in out
    assert any(s["file_path"] == "pkg" for s in tools.sources)


def test_tool_file_dependencies_imports_and_importers(tmp_path, monkeypatch):
    tools = _tools(tmp_path, monkeypatch)
    out = tools.run("file_dependencies", {"path": "pkg/util.py"})
    assert "Imported by (1): pkg/core.py" in out
    out = tools.run("file_dependencies", {"path": "pkg/core.py"})
    assert "Imports (1): pkg/util.py" in out
    assert "Python and JS/TS only" in tools.run("file_dependencies", {"path": "README.md"})
