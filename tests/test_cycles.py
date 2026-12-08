import pytest

from app.dashboard import dependency_graph_service as graph_service
from app.services.import_graph import (
    PythonResolver,
    build_import_edges,
    example_cycle,
    resolve_js_imports,
    strongly_connected_components,
)


# ---------- Python import resolution ----------

FILES = {
    "src/pkg/__init__.py", "src/pkg/a.py", "src/pkg/b.py", "src/pkg/types.py",
    "src/pkg/sub/__init__.py", "src/pkg/sub/c.py",
    "scripts/run.py", "scripts/helper.py", "main.py", "utils.py",
}


def targets(importer, source):
    return dict(PythonResolver(FILES).resolve(importer, source))


def test_relative_imports_resolve_by_level():
    out = targets("src/pkg/a.py", "from .b import X\nfrom .sub import c\nfrom .sub.c import Y\n")
    assert out == {"src/pkg/b.py": False, "src/pkg/sub/c.py": False}
    assert targets("src/pkg/sub/c.py", "from .. import a\nfrom ..b import X\n") == {
        "src/pkg/a.py": False, "src/pkg/b.py": False}


def test_from_dot_import_a_name_depends_on_the_package_init():
    assert targets("src/pkg/a.py", "from . import some_function\n") == {"src/pkg/__init__.py": False}
    assert targets("src/pkg/a.py", "from . import b\n") == {"src/pkg/b.py": False}


def test_absolute_imports_use_source_roots_so_src_layouts_work():
    assert targets("main.py", "import pkg.a\nfrom pkg import b\n") == {
        "src/pkg/a.py": False, "src/pkg/b.py": False}
    assert targets("src/pkg/a.py", "from pkg.sub import c\n") == {"src/pkg/sub/c.py": False}


def test_stdlib_names_do_not_match_sibling_files_inside_a_package():
    # `import types` in a package is the stdlib module, not src/pkg/types.py.
    assert targets("src/pkg/a.py", "import types\nimport json\nimport os.path\n") == {}
    # ...but in a plain scripts folder, sibling imports do work.
    assert targets("scripts/run.py", "import helper\n") == {"scripts/helper.py": False}
    assert targets("main.py", "import utils\n") == {"utils.py": False}


def test_type_checking_imports_are_ignored_and_function_imports_are_lazy():
    source = (
        "from typing import TYPE_CHECKING\n"
        "if TYPE_CHECKING:\n    from .b import OnlyForTypes\n"
        "else:\n    from .sub import c\n"
        "def f():\n    from . import b\n"
    )
    # TYPE_CHECKING body skipped; the else-branch import is real; the one in f() is lazy.
    assert targets("src/pkg/a.py", source) == {"src/pkg/sub/c.py": False, "src/pkg/b.py": True}


def test_a_real_import_wins_over_a_lazy_one_and_bad_source_is_safe():
    out = targets("src/pkg/a.py", "from .b import X\ndef f():\n    from .b import Y\n")
    assert out == {"src/pkg/b.py": False}
    assert targets("src/pkg/a.py", "def broken(:\n") == {}
    assert targets("src/pkg/a.py", "from .b import *\n") == {"src/pkg/b.py": False}


# ---------- JavaScript / TypeScript ----------

JS_FILES = {"web/app.ts", "web/util.ts", "web/lib/index.js", "web/lib/math.js", "web/view.tsx"}


def test_js_relative_imports_resolve_with_extensions_and_index_files():
    source = (
        "import { x } from './util';\n"
        "import lib from './lib';\n"
        "export * from './view';\n"
        "const m = require('./lib/math.js');\n"
        "import React from 'react';\n"
        "import '@/alias/thing';\n"
        "import Z from '../outside/escape';\n"
    )
    out = dict(resolve_js_imports("web/app.ts", source, JS_FILES))
    assert out == {"web/util.ts": False, "web/lib/index.js": False, "web/view.tsx": False, "web/lib/math.js": False}


def test_js_dynamic_import_is_lazy():
    out = dict(resolve_js_imports("web/app.ts", "const mod = await import('./util');", JS_FILES))
    assert out == {"web/util.ts": True}


# ---------- cycle algorithms ----------

def test_strongly_connected_components_and_example_cycle():
    adjacency = {"a": {"b"}, "b": {"c"}, "c": {"a", "d"}, "d": {"e"}, "e": {"d"}, "f": {"a"}, "g": set()}
    components = sorted(sorted(c) for c in strongly_connected_components(adjacency))
    assert components == [["a", "b", "c"], ["d", "e"]]
    assert example_cycle(["a", "b", "c"], adjacency) == ["a", "b", "c", "a"]
    assert example_cycle(["d", "e"], adjacency) == ["d", "e", "d"]


def test_very_deep_graphs_do_not_hit_the_recursion_limit():
    n = 20000
    adjacency = {str(i): {str(i + 1)} for i in range(n)}
    adjacency[str(n)] = {"0"}                          # one giant cycle
    components = strongly_connected_components(adjacency)
    assert len(components) == 1 and len(components[0]) == n + 1


# ---------- graph enrichment ----------

@pytest.fixture
def cyclic_repo(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    (root / "app").mkdir(parents=True)
    (root / "app" / "__init__.py").write_text("")
    (root / "app" / "a.py").write_text("from .b import fb\n\ndef fa():\n    return fb()\n")
    (root / "app" / "b.py").write_text("from .a import fa\n\ndef fb():\n    return fa()\n")      # a <-> b cycle
    (root / "app" / "c.py").write_text("from .d import fd\n")
    (root / "app" / "d.py").write_text("def fd():\n    from .c import something\n    return 1\n")  # lazy: no cycle
    monkeypatch.setattr(graph_service, "get_repository_path", lambda _id: str(root))

    files = {"app/__init__.py", "app/a.py", "app/b.py", "app/c.py", "app/d.py"}
    nodes = [{"id": f"file:r:{p}", "label": p.split("/")[-1], "group": "File", "type": "file", "path": p} for p in sorted(files)]
    nodes += [
        {"id": "s:fa", "label": "fa", "group": "Symbol", "type": "function", "path": "app/a.py"},
        {"id": "s:fb", "label": "fb", "group": "Symbol", "type": "function", "path": "app/b.py"},
        {"id": "s:fd", "label": "fd", "group": "Symbol", "type": "function", "path": "app/d.py"},
    ]
    edges = [
        {"from": "s:fa", "to": "s:fb", "label": "CALLS"},
        {"from": "s:fb", "to": "s:fa", "label": "CALLS"},      # call cycle
        {"from": "s:fd", "to": "s:fd", "label": "CALLS"},      # recursion
    ]
    return {"repository_id": "r", "nodes": nodes, "edges": edges}


def test_import_and_call_cycles_are_flagged_on_edges(cyclic_repo):
    graph_service._enrich_with_imports_and_cycles(cyclic_repo, "r")
    imports = {(e["from"].split(":")[-1], e["to"].split(":")[-1]): e for e in cyclic_repo["edges"] if e["label"] == "IMPORTS"}

    assert imports[("app/a.py", "app/b.py")]["is_cycle"] and imports[("app/b.py", "app/a.py")]["is_cycle"]
    assert not imports[("app/c.py", "app/d.py")].get("is_cycle")
    assert imports[("app/d.py", "app/c.py")]["lazy"] is True and not imports[("app/d.py", "app/c.py")].get("is_cycle")

    kinds = [c["kind"] for c in cyclic_repo["cycles"]]
    assert kinds == ["imports", "calls", "recursion"]
    assert cyclic_repo["cycles"][0]["labels"] == ["app/a.py", "app/b.py"]
    assert cyclic_repo["cycles"][1]["example"][0].startswith("fa (app/a.py)")


def test_cycles_view_shows_only_cycle_members_and_edges(cyclic_repo, monkeypatch):
    graph_service._enrich_with_imports_and_cycles(cyclic_repo, "r")
    monkeypatch.setattr(graph_service, "_load_full_graph", lambda _id: cyclic_repo)

    view = graph_service.get_cycles_graph("r")
    assert view["status"] == "ok" and view["counts"] == {"imports": 1, "calls": 1, "recursion": 1}
    labels = {n["label"] for n in view["nodes"]}
    assert labels == {"a.py", "b.py", "fa", "fb"}                     # no c.py/d.py, no fd
    assert all(e["is_cycle"] for e in view["edges"]) and len(view["edges"]) == 4
    assert all(n["isTarget"] for n in view["nodes"])
    assert view["cycles"][0]["kind"] == "imports"
    assert all(c["kind"] != "recursion" for c in view["cycles"])


def test_a_repo_without_cycles_reports_none(tmp_path, monkeypatch):
    root = tmp_path / "clean"
    root.mkdir()
    (root / "x.py").write_text("import y\n")
    (root / "y.py").write_text("VALUE = 1\n")
    monkeypatch.setattr(graph_service, "get_repository_path", lambda _id: str(root))
    clean = {"repository_id": "c", "edges": [], "nodes": [
        {"id": "fx", "label": "x.py", "group": "File", "type": "file", "path": "x.py"},
        {"id": "fy", "label": "y.py", "group": "File", "type": "file", "path": "y.py"},
    ]}
    graph_service._enrich_with_imports_and_cycles(clean, "c")
    assert [e["label"] for e in clean["edges"]] == ["IMPORTS"] and clean["cycles"] == []

    monkeypatch.setattr(graph_service, "_load_full_graph", lambda _id: clean)
    view = graph_service.get_cycles_graph("c")
    assert view["status"] == "no_cycles" and view["nodes"] == [] and view["edges"] == []


def test_searching_a_file_includes_the_files_it_imports(cyclic_repo):
    graph_service._enrich_with_imports_and_cycles(cyclic_repo, "r")
    cyclic_repo["edges"] += [{"from": "file:r:app", "to": f"file:r:{p}", "label": "CONTAINS"} for p in ()]
    result = graph_service.filter_dependency_graph_with_ancestors(cyclic_repo, "c.py")
    labels = {n["label"] for n in result["nodes"]}
    assert {"c.py", "d.py"} <= labels                                   # d.py is imported by c.py
    assert any(e["label"] == "IMPORTS" for e in result["edges"])


def test_build_import_edges_ignores_missing_and_huge_files(tmp_path):
    (tmp_path / "ok.py").write_text("import other\n")
    (tmp_path / "other.py").write_text("")
    ids = {"ok.py": "1", "other.py": "2", "ghost.py": "3"}        # ghost.py is not on disk
    assert build_import_edges(tmp_path, ids) == [{"from": "1", "to": "2", "label": "IMPORTS", "lazy": False}]


def test_dunder_methods_do_not_create_false_call_cycles():
    nodes = [
        {"id": "i1", "label": "A.__init__", "group": "Symbol", "type": "function", "path": "m.py"},
        {"id": "i2", "label": "B.__init__", "group": "Symbol", "type": "function", "path": "m.py"},
        {"id": "x", "label": "x", "group": "Symbol", "type": "function", "path": "m.py"},
        {"id": "y", "label": "y", "group": "Symbol", "type": "function", "path": "m.py"},
    ]
    edges = [
        {"from": "i1", "to": "i2", "label": "CALLS"}, {"from": "i2", "to": "i1", "label": "CALLS"},   # super().__init__ noise
        {"from": "x", "to": "y", "label": "CALLS"}, {"from": "y", "to": "x", "label": "CALLS"},       # a real loop
    ]
    graph = {"repository_id": "r", "nodes": nodes, "edges": edges}
    graph_service._enrich_with_imports_and_cycles(graph, "r")
    assert [c["labels"] for c in graph["cycles"]] == [["x (m.py)", "y (m.py)"]]
    assert not edges[0].get("is_cycle") and edges[2]["is_cycle"]
