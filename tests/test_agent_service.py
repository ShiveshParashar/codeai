import hashlib

import pytest

from app.services import agent_service, repo_profile_service, vector_service
from app.services.chunking_service import (
    chunk_generic_file,
    chunk_markdown_file,
    chunk_source_file,
)
from app.services.code_parser import parse_python_file
from app.services.repo_profile_service import build_repo_profile, profile_to_text


def _fake_embeddings(texts):
    vectors = []
    for text in texts:
        digest = hashlib.sha256(text.encode()).digest()
        vectors.append([byte / 255 for byte in digest[:16]])
    return vectors


@pytest.fixture
def repo(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    (root / "src").mkdir(parents=True)
    (root / "node_modules" / "x").mkdir(parents=True)
    (root / "README.md").write_text("# Demo\nintro\n```\n# not a heading\n```\n## Setup\nrun it\n")
    (root / "Dockerfile").write_text("FROM python:3.12\nCMD python main.py\n")
    (root / "requirements.txt").write_text("fastapi\n")
    (root / "main.py").write_text("print('hi')\n")
    (root / "src" / "service.py").write_text(
        "class Service:\n    def run(self):\n        return 1\n\ndef helper():\n    return 2\n"
    )
    (root / "src" / "app.js").write_text("function start() {\n  return 1;\n}\n")
    (root / "node_modules" / "x" / "skip.js").write_text("function skip() {}\n")

    monkeypatch.setattr(repo_profile_service, "PROFILE_DIR", tmp_path / "profiles")
    monkeypatch.setattr(vector_service, "CHROMA_PATH", tmp_path / "chroma")
    monkeypatch.setattr(vector_service, "_client", None)
    monkeypatch.setattr(
        "app.services.embedding_service.generate_embeddings", _fake_embeddings
    )
    monkeypatch.setattr(
        "app.services.embedding_service.generate_embedding",
        lambda text: _fake_embeddings([text])[0],
    )
    return root


def test_methods_are_prefixed_with_class():
    names = {s["name"] for s in parse_python_file("a.py", "class A:\n    def m(self): pass\n")}
    assert names == {"A", "A.m"}


def test_markdown_chunks_ignore_headings_in_code_fences():
    content = "# One\ntext\n```\n# fake\n```\n## Two\nmore\n"
    names = [c["symbol_name"] for c in chunk_markdown_file("R.md", content)]
    assert names == ["One", "Two"]


def test_every_file_type_is_chunked():
    assert chunk_source_file("Dockerfile", "FROM x\n")[0]["symbol_type"] == "config"
    assert chunk_source_file("pkg/a.json", "{}")[0]["symbol_type"] == "config"
    assert chunk_source_file("a.py", "x = 1\n")[0]["symbol_type"] == "module"
    assert chunk_source_file("empty.py", "   \n") == []
    assert chunk_generic_file("a.txt", "x", symbol_type="config")[0]["symbol_name"] == "config"


def test_profile_counts_and_skips(repo):
    profile = build_repo_profile(str(repo))
    assert profile["total_files"] == 6  # node_modules skipped
    assert not any("node_modules" in path for path in profile["files"])
    languages = {item["language"]: item for item in profile["languages"]}
    assert languages["Markdown"]["percent"] == 0
    assert languages["Python"]["percent"] > 0
    assert "main.py" in profile["entry_points"]
    assert "README.md" in profile["manifests"]
    text = profile_to_text(profile, detailed=True)
    assert "computed by scanning every file, not guessed" in text
    assert "unavailable" in profile_to_text(None)


def test_classification(repo):
    profile = build_repo_profile(str(repo))
    classify = agent_service.classify_question
    assert classify("explain src/service.py", profile) == "file"
    assert classify("what does main.py do?", profile) == "file"
    assert classify("which languages are used?", profile) == "stats"
    assert classify("how many files are there", profile) == "stats"
    assert classify("how do I install and run this?", profile) == "setup"
    assert classify("what is the folder structure?", profile) == "overview"
    assert classify("where is login handled?", profile) == "code"
    assert classify("which languages are used?", None) == "stats"


def test_index_and_answer_end_to_end(repo, monkeypatch):
    from app.services import indexing_service

    monkeypatch.setattr(indexing_service, "get_repository_path", lambda _id: str(repo))
    result = indexing_service.index_repository("test-repo")
    assert result["status"] == "indexed"
    assert {l["language"] for l in result["languages"]} >= {"Python", "JavaScript"}

    chunks = vector_service.get_file_chunks("test-repo", "src/service.py")
    assert [c["metadata"]["symbol_name"] for c in chunks] == ["Service", "Service.run", "helper"]
    assert vector_service.search_code("test-repo", "helper", limit=3)[0]["id"]

    captured = {}
    monkeypatch.setattr(
        "app.services.llm_service._chat_completion",
        lambda system_prompt, user_prompt, max_tokens=0, history=None: captured.update(
            system=system_prompt, user=user_prompt
        ) or "ok",
    )

    out = agent_service.answer_question("test-repo", "explain src/service.py")
    assert out["intent"] == "file" and out["answer"] == "ok"
    assert any(s["symbol_name"] == "Service.run" for s in out["sources"])
    assert captured["user"].startswith("Developer question:\nexplain src/service.py")
    assert captured["user"].count("explain src/service.py") >= 2

    out = agent_service.answer_question("test-repo", "which languages are used?")
    assert out["intent"] == "stats"
    assert "Python" in captured["user"]


def test_answer_without_index_does_not_crash(repo, monkeypatch):
    monkeypatch.setattr("app.services.llm_service._chat_completion", lambda **kw: "ok")
    context, sources, intent = agent_service.build_context("never-indexed", "where is X?")
    assert intent == "code" and sources == []
    assert "unavailable" in context


def test_long_prompt_keeps_question_at_both_ends():
    from app.services.llm_service import _fit_prompt

    prompt = "QUESTION-START\n" + "x" * 50000 + "\nQUESTION-END"
    fitted = _fit_prompt(prompt)
    assert len(fitted) <= 30000
    assert fitted.startswith("QUESTION-START") and fitted.endswith("QUESTION-END")


SAMPLES = {
    "A.kt": ("class Repo {\n    suspend fun load(id: Int): String {\n        return \"x\"\n    }\n}\n", ["Repo", "load"]),
    "a.swift": ("struct User {\n    func greet() -> String {\n        return \"hi\"\n    }\n}\n", ["User", "greet"]),
    "A.cs": ("public class Svc\n{\n    public async Task<int> Run(int x)\n    {\n        return x;\n    }\n}\n", ["Svc", "Run"]),
    "a.dart": ("class Widget {\n  void build(int x) {\n    print(x);\n  }\n}\n", ["Widget", "build"]),
    "A.scala": ("object Main {\n  def run(x: Int): Int = {\n    x\n  }\n}\n", ["Main", "run"]),
    "run.sh": ("deploy() {\n  echo hi\n}\nfunction clean {\n  rm -rf x\n}\n", ["deploy", "clean"]),
    "a.go": ("package main\n\nfunc Handle(w int) {\n\tif w > 1 {\n\t\treturn\n\t}\n}\n", ["Handle"]),
    "a.js": ("function start() {\n  const x = {a: 1};\n  return x;\n}\nconst other = 1;\n", ["start"]),
}


@pytest.mark.parametrize("path", SAMPLES)
def test_symbol_chunks_for_many_languages(path):
    source, expected = SAMPLES[path]
    chunks = chunk_source_file(path, source)
    assert [c["symbol_name"] for c in chunks] == expected


def test_function_chunks_contain_the_whole_body():
    chunk = chunk_source_file("a.js", SAMPLES["a.js"][0])[0]
    assert chunk["end_line"] == 4 and "return x;" in chunk["content"]
    kotlin = {c["symbol_name"]: c for c in chunk_source_file("A.kt", SAMPLES["A.kt"][0])}
    assert kotlin["load"]["end_line"] == 4 and kotlin["Repo"]["end_line"] == 5
    assert kotlin["load"]["language"] == "kotlin"


def test_profile_counts_folders_and_is_built_lazily(repo, monkeypatch):
    profile = build_repo_profile(str(repo))
    assert profile["total_folders"] == 1 and profile["folders"] == ["src"]
    assert "Total folders" in profile_to_text(profile)

    monkeypatch.setattr("app.services.repository_service.get_repository_path", lambda _id: str(repo))
    assert repo_profile_service.load_profile("fresh") is None
    built = repo_profile_service.ensure_profile("fresh")
    assert built["total_folders"] == 1
    assert repo_profile_service.load_profile("fresh") is not None
    assert agent_service.classify_question("how many folders are there?", built) == "stats"


def test_identifier_extraction_prefers_code_names():
    ids = agent_service.extract_identifiers("In detail, how does predict_datapoint use ScalerModel and Service.run?")
    assert ids[:3] == ["predict_datapoint", "ScalerModel", "Service.run"]
    assert "detail" not in ids and "how" not in ids


def test_exact_symbol_and_whole_file_and_relations(repo, monkeypatch):
    from app.services import indexing_service

    monkeypatch.setattr(indexing_service, "get_repository_path", lambda _id: str(repo))
    monkeypatch.setattr("app.services.repository_service.get_repository_path", lambda _id: str(repo))
    indexing_service.index_repository("r2")

    hits = vector_service.find_chunks_containing("r2", "helper")
    assert any(h["metadata"]["symbol_name"] == "helper" for h in hits)

    context, sources, intent = agent_service.build_context("r2", "explain src/service.py in detail")
    assert intent == "file" and "FULL FILE src/service.py" in context
    assert sources[0]["file_path"] == "src/service.py"

    monkeypatch.setattr(
        "app.dashboard.dependency_graph_service.load_full_graph",
        lambda _id: {
            "nodes": [
                {"id": "a", "label": "helper", "group": "Symbol", "path": "src/service.py"},
                {"id": "b", "label": "Service.run", "group": "Symbol", "path": "src/service.py"},
            ],
            "edges": [{"from": "b", "to": "a", "label": "CALLS"}],
        },
    )
    context, _, intent = agent_service.build_context("r2", "who calls helper?")
    assert intent == "relations"
    assert "called by: Service.run" in context


def test_history_is_passed_and_short_followups_reuse_previous_question(repo, monkeypatch):
    seen = {}
    monkeypatch.setattr(
        agent_service, "search_code",
        lambda repo_id, query, limit=0: seen.setdefault("q", query) and [],
    )
    history = [{"role": "user", "content": "how does Service work"}, {"role": "assistant", "content": "..."}]
    agent_service.build_context("never", "explain more", history)
    assert "how does Service work" in seen["q"]

    from app.services.llm_service import _history_messages
    msgs = _history_messages(history + [{"role": "system", "content": "x"}])
    assert [m["role"] for m in msgs] == ["user", "assistant"]


def test_lazy_graph_expands_one_level_at_a_time(repo, monkeypatch):
    from app.dashboard import dependency_graph_service as graph

    monkeypatch.setattr(graph, "get_repository_path", lambda _id: str(repo))
    top = graph.get_lazy_graph_children("rid")
    labels = {n["label"]: n for n in top["nodes"]}
    assert set(labels) == {"repo", "src", "README.md", "Dockerfile", "requirements.txt", "main.py"}
    assert "node_modules" not in labels and labels["src"]["has_children"]

    inner = graph.get_lazy_graph_children("rid", labels["src"]["id"])
    files = {n["label"]: n for n in inner["nodes"]}
    assert set(files) == {"service.py", "app.js"}

    symbols = graph.get_lazy_graph_children("rid", files["service.py"]["id"])
    assert {(n["label"], n["type"]) for n in symbols["nodes"]} == {
        ("Service", "class"), ("Service.run", "function"), ("helper", "function")
    }
    assert {e["label"] for e in symbols["edges"]} == {"DEFINES"}

    with pytest.raises(ValueError):
        graph.get_lazy_graph_children("rid", "folder:rid:../../etc")


def test_lazy_graph_pages_large_folders(repo, monkeypatch):
    from app.dashboard import dependency_graph_service as graph

    big = repo / "big"
    big.mkdir()
    for i in range(7):
        (big / f"f{i}.txt").write_text("x")
    monkeypatch.setattr(graph, "get_repository_path", lambda _id: str(repo))
    page = graph.get_lazy_graph_children("rid", "folder:rid:big", limit=3)
    assert page["total_children"] == 7 and page["has_more"]
    more = page["nodes"][-1]
    assert more["type"] == "more" and more["label"] == "+4 more" and more["offset"] == 3
    rest = graph.get_lazy_graph_children("rid", "folder:rid:big", offset=3, limit=500)
    assert len(rest["nodes"]) == 4 and not rest["has_more"]


def test_overview_without_readme_uses_code_map_and_entry_points(repo, monkeypatch):
    from app.services import indexing_service

    (repo / "README.md").unlink()
    monkeypatch.setattr(indexing_service, "get_repository_path", lambda _id: str(repo))
    monkeypatch.setattr("app.services.repository_service.get_repository_path", lambda _id: str(repo))
    indexing_service.index_repository("nr")

    context, _, intent = agent_service.build_context("nr", "what does this project do?")
    assert intent == "overview"
    assert "README: none in this repository" in context
    assert "CODE MAP" in context and "src/service.py: Service, Service.run, helper" in context
    assert "FULL FILE main.py" in context


def test_indexing_flushes_in_batches(repo, monkeypatch):
    from app.services import indexing_service

    stored = []
    monkeypatch.setattr(indexing_service, "get_repository_path", lambda _id: str(repo))
    monkeypatch.setattr(indexing_service, "STORE_BATCH_CHUNKS", 2)
    monkeypatch.setattr(indexing_service, "store_chunks", lambda _id, batch: stored.append(len(batch)) or len(batch))
    result = indexing_service.index_repository("b")
    assert len(stored) > 1 and result["total_chunks"] == sum(stored)


def test_function_questions_are_classified(repo):
    profile = build_repo_profile(str(repo))
    classify = agent_service.classify_question
    assert classify("explain all the functions in this repo", profile) == "functions"
    assert classify("what functions are there?", profile) == "functions"
    assert classify("explain the function helper", profile) == "functions"
    assert classify("explain src/service.py", profile) == "file"
    assert classify("where is login handled?", profile) == "code"


def test_file_context_outlines_every_function_with_callers(repo, monkeypatch):
    from app.services import indexing_service

    monkeypatch.setattr(indexing_service, "get_repository_path", lambda _id: str(repo))
    monkeypatch.setattr("app.services.repository_service.get_repository_path", lambda _id: str(repo))
    indexing_service.index_repository("fx")
    monkeypatch.setattr(
        "app.dashboard.dependency_graph_service.load_full_graph",
        lambda _id: {
            "nodes": [
                {"id": "a", "label": "helper", "group": "Symbol", "path": "src/service.py"},
                {"id": "b", "label": "Service.run", "group": "Symbol", "path": "src/service.py"},
            ],
            "edges": [{"from": "b", "to": "a", "label": "CALLS"}],
        },
    )

    context, _, intent = agent_service.build_context("fx", "explain src/service.py")
    assert intent == "file"
    assert "FUNCTIONS AND CLASSES IN THIS FILE" in context
    assert "- Service.run (function), lines 2-3" in context
    assert "- helper (function)" in context
    assert "helper (src/service.py):\n  called by: Service.run" in context

    context, _, intent = agent_service.build_context("fx", "explain the function helper")
    assert intent == "functions" and "CODE MAP" in context and "called by: Service.run" in context


def test_deleting_a_repository_also_drops_its_index(repo, monkeypatch, tmp_path):
    from app.services import indexing_service, repository_service

    rid = "9b2f1c3e-5d7a-4c18-8a41-0e6d2f7b9a10"
    monkeypatch.setattr(indexing_service, "get_repository_path", lambda _id: str(repo))
    indexing_service.index_repository(rid)
    assert vector_service.get_collection(rid).count() > 0
    assert repo_profile_service.load_profile(rid) is not None

    # Point the clone folder at a throwaway copy so only that is deleted.
    clones = tmp_path / "clones"
    (clones / rid).mkdir(parents=True)
    monkeypatch.setattr(repository_service, "REPOSITORY_DIR", clones)
    monkeypatch.chdir(tmp_path)
    (tmp_path / "repo_profiles").mkdir()
    (tmp_path / "repo_profiles" / f"{rid}.json").write_text("{}")

    assert repository_service.delete_repository(rid) is True
    assert not (clones / rid).exists()
    assert not (tmp_path / "repo_profiles" / f"{rid}.json").exists()
    names = [c.name for c in vector_service._get_client().list_collections()]
    assert f"repo_{rid.replace('-', '')}" not in names
