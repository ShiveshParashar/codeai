from app.services import vector_service
from app.services.embedding_text import (
    build_embedding_text, compact_code, expand_query, keyword_score, query_keywords, split_identifier,
)


def test_split_identifier_handles_styles_and_paths():
    assert split_identifier("getUserByID") == ["get", "user", "by", "id"]
    assert split_identifier("get_user_by_id") == ["get", "user", "by", "id"]
    assert split_identifier("app/api/AuthService.py") == ["app", "api", "auth", "service", "py"]
    assert split_identifier("") == []


def test_compact_code_drops_blank_lines_and_limits_size():
    code = "def f():\n\n    x  =   1\n\n\n    return x\n"
    assert compact_code(code) == "def f():\nx = 1\nreturn x"
    assert len(compact_code("a\n" * 5000, limit=100)) == 100


def test_embedding_text_leads_with_description_and_is_bounded():
    chunk = {"file_path": "app/api/auth.py", "symbol_name": "verifyToken", "symbol_type": "function",
             "content": "def verifyToken(t):\n    " + "x = 1\n    " * 2000}
    text = build_embedding_text(chunk)
    assert text.startswith("function verify token in app api auth py")
    assert "Path: app/api/auth.py" in text and len(text) < 1300


def test_query_keywords_and_expansion():
    assert query_keywords("Where is get_user_by_id used?") == ["get", "user"]
    assert query_keywords("how does the login work") == ["login"]
    assert "get user by id" in expand_query("where is get_user_by_id used")
    assert "verify token" in expand_query("what does verifyToken do")
    assert expand_query("how does login work") == "how does login work"


def test_keyword_score_prefers_name_over_content():
    meta = {"symbol_name": "login_user", "file_path": "auth.py"}
    assert keyword_score(["login"], meta, "") == 1.0
    assert keyword_score(["token"], meta, "check the token here") == 0.4
    assert keyword_score(["zzz"], meta, "nothing") == 0.0
    assert keyword_score([], meta, "x") == 0.0


class FakeCollection:
    def __init__(self, rows):
        self.rows = rows  # (id, path, symbol, distance, content)

    def count(self):
        return len(self.rows)

    def query(self, query_embeddings, n_results):
        rows = self.rows[:n_results]
        return {
            "ids": [[r[0] for r in rows]],
            "documents": [[r[4] for r in rows]],
            "metadatas": [[{"file_path": r[1], "symbol_name": r[2]} for r in rows]],
            "distances": [[r[3] for r in rows]],
        }


def _search(monkeypatch, rows, query, limit):
    monkeypatch.setattr(vector_service, "get_collection", lambda _id: FakeCollection(rows))
    monkeypatch.setattr("app.services.embedding_service.generate_embedding", lambda text: [0.0])
    return vector_service.search_code("r", query, limit=limit)


def test_keyword_match_beats_slightly_closer_vector(monkeypatch):
    rows = [
        ("a", "util.py", "helper", 0.30, "misc"),
        ("b", "auth.py", "login_user", 0.40, "def login_user(): ..."),
    ]
    results = _search(monkeypatch, rows, "how does login work", limit=2)
    assert [r["id"] for r in results] == ["b", "a"]
    assert results[0]["distance"] == 0.40 and "_score" not in results[0]


def test_one_file_cannot_crowd_out_the_rest(monkeypatch):
    rows = [(f"big{i}", "big.py", f"f{i}", 0.10 + i * 0.01, "x") for i in range(6)]
    rows += [("other", "small.py", "g", 0.60, "x")]
    results = _search(monkeypatch, rows, "something unrelated", limit=4)
    ids = [r["id"] for r in results]
    assert ids.count("other") == 1 and sum(i.startswith("big") for i in ids) == 3


def test_empty_collection_returns_nothing(monkeypatch):
    assert _search(monkeypatch, [], "anything", limit=3) == []
