import pytest
from fastapi.testclient import TestClient

from app.services import tour_ask_service as ask
from app.services import tour_service as tour

RID = "0f8fad5b-d9cb-469f-a165-70867728950e"


def file_node(path):
    return {"id": f"file:{path}", "label": path.split("/")[-1], "group": "File", "type": "file", "path": path}


def fn_node(path, name, start, end):
    return {"id": f"fn:{path}:{name}", "label": name, "group": "Symbol", "type": "function", "path": path,
            "title": f"{name}\nType: function\nFile: {path}\nLines: {start}-{end}"}


def imports(a, b):
    return {"from": f"file:{a}", "to": f"file:{b}", "label": "IMPORTS"}


GRAPH = {
    "nodes": [
        file_node("app/main.py"), file_node("app/routes/payments.py"), file_node("app/services/billing.py"),
        file_node("app/services/stripe_gateway.py"), file_node("app/models/invoice.py"),
        file_node("app/routes/users.py"), file_node("app/models/user.py"), file_node("app/utils.py"),
        file_node("tests/test_payments.py"),
        fn_node("app/routes/payments.py", "create_payment", 4, 20),
        fn_node("app/services/billing.py", "charge_card", 6, 30),
        fn_node("app/services/billing.py", "send_receipt", 32, 40),
        fn_node("app/services/stripe_gateway.py", "call_gateway", 3, 15),
        fn_node("app/models/invoice.py", "Invoice", 1, 25),
        fn_node("app/routes/users.py", "list_users", 5, 9),
    ],
    "edges": [
        imports("app/main.py", "app/routes/payments.py"), imports("app/main.py", "app/routes/users.py"),
        imports("app/routes/payments.py", "app/services/billing.py"),
        imports("app/services/billing.py", "app/services/stripe_gateway.py"),
        imports("app/services/billing.py", "app/models/invoice.py"),
        imports("app/routes/users.py", "app/models/user.py"),
        imports("app/services/billing.py", "app/utils.py"), imports("app/routes/users.py", "app/utils.py"),
        imports("tests/test_payments.py", "app/routes/payments.py"),
        *[{"from": f"file:{n['path']}", "to": n["id"], "label": "DEFINES"} for n in []],
    ],
}
for node in GRAPH["nodes"]:
    if node["type"] == "function":
        GRAPH["edges"].append({"from": f"file:{node['path']}", "to": node["id"], "label": "DEFINES"})


@pytest.fixture
def fake_repo(tmp_path, monkeypatch):
    monkeypatch.setattr("app.dashboard.dependency_graph_service.load_full_graph", lambda _id: GRAPH)
    monkeypatch.setattr("app.services.repository_service.get_repository_path", lambda _id: str(tmp_path))
    monkeypatch.setattr("app.services.repo_profile_service.ensure_profile",
                        lambda _id: {"entry_points": ["app/main.py"], "files": []})
    monkeypatch.setattr(ask, "_semantic_hits", lambda repo, question: [])
    monkeypatch.setattr(ask, "ai_ask_explanations", lambda *a, **k: None)
    ask.invalidate_ask()
    return tmp_path


# ---------- understanding the question

def test_question_terms_drop_filler_and_stem():
    assert ask.question_terms("show me how payments work") == ["payment"]
    assert ask.question_terms("How does user login get handled?") == ["user", "login", "handled"] or \
        ask.question_terms("How does user login get handled?")[:2] == ["user", "login"]
    assert ask.question_terms("show me how it works") == []


def test_words_split_snake_camel_and_paths():
    assert ask._words("app/routes/StripeGateway_v2.py") == ["app", "routes", "stripe", "gateway", "v2", "py"]


# ---------- finding and ordering

def test_payment_question_finds_the_payment_flow_in_flow_order(fake_repo):
    result = ask.ask_tour(RID, "show me how payments work")
    paths = [s["path"] for s in result["stops"]]

    assert paths[0] == "app/routes/payments.py"                      # where the request enters
    assert paths.index("app/services/billing.py") < paths.index("app/models/invoice.py")
    assert "app/routes/users.py" not in paths and "tests/test_payments.py" not in paths
    assert 2 <= len(paths) <= ask.MAX_ASK_STOPS
    assert result["kind"] == "custom" and result["question"] == "show me how payments work"


def test_a_bridge_file_needs_some_evidence_of_its_own(fake_repo, monkeypatch):
    # billing.py links the two files that match "gateway invoice", but nothing else says it is relevant.
    paths = [s["path"] for s in ask.ask_tour(RID, "gateway invoice")["stops"]]
    assert {"app/services/stripe_gateway.py", "app/models/invoice.py"} <= set(paths)
    assert "app/services/billing.py" not in paths

    # A weak signal (a low-ranked semantic hit) is enough for a connecting file to be included.
    ask.invalidate_ask()
    monkeypatch.setattr(ask, "_semantic_hits", lambda repo, q: [
        {"metadata": {"file_path": "app/services/billing.py", "symbol_name": "charge_card", "start_line": 6}}])
    paths = [s["path"] for s in ask.ask_tour(RID, "gateway invoice")["stops"]]
    assert "app/services/billing.py" in paths


def test_supporting_stops_do_not_claim_relevance(fake_repo):
    stop = {"path": "app/api/users.py", "role": "routing", "imports": [], "imported_by": ["app/main.py"],
            "symbols": [], "supporting": True}
    text = ask.rule_based_ask_text(stop, "how does login work")
    assert "supporting step" in text and "relevant to" not in text


def test_stops_cite_relevant_symbols_with_real_lines(fake_repo):
    result = ask.ask_tour(RID, "show me how payments work")
    billing = next(s for s in result["stops"] if s["path"] == "app/services/billing.py")
    assert {"path": "app/services/billing.py", "line": 6, "label": "charge_card()"} in billing["citations"]
    entry = result["stops"][0]
    assert "`app/routes/payments.py:4`" in entry["text"] and "payments" in entry["text"]
    assert "supporting step" in billing["text"]          # reached by following imports, not by a match


def test_semantic_hits_can_surface_code_that_names_do_not(fake_repo, monkeypatch):
    monkeypatch.setattr(ask, "_semantic_hits", lambda repo, q: [
        {"metadata": {"file_path": "app/utils.py", "symbol_name": None, "start_line": 1}},
    ])
    paths = [s["path"] for s in ask.ask_tour(RID, "money handling")["stops"]]
    assert "app/utils.py" in paths


def test_content_scan_finds_code_when_names_and_index_say_nothing(fake_repo):
    (fake_repo / "app").mkdir()
    (fake_repo / "app" / "utils.py").write_text("# refund helpers\ndef refund_total():\n    refund = 1\n    return refund\n")
    paths = [s["path"] for s in ask.ask_tour(RID, "refund")["stops"]]
    assert paths == ["app/utils.py"]


def test_unrelated_or_empty_questions_get_a_friendly_error(fake_repo):
    with pytest.raises(tour.TourError, match="could not find code"):
        ask.ask_tour(RID, "quantum entanglement")
    with pytest.raises(tour.TourError, match="Say what you want"):
        ask.ask_tour(RID, "show me how it works")
    with pytest.raises(tour.TourError):
        ask.ask_tour(RID, "   ")


# ---------- explanations

def test_ai_text_is_used_only_with_real_citations(fake_repo, monkeypatch):
    def fake(stops, question, name, root):
        return {"summary": "Payments flow from the route into billing.",
                "stops": {1: {"title": "Payment endpoint", "text": "The request lands in `app/routes/payments.py:4`."},
                          2: {"title": "Invented", "text": "See `app/ghost.py:1`."}}}
    monkeypatch.setattr(ask, "ai_ask_explanations", fake)
    result = ask.ask_tour(RID, "show me how payments work")

    assert result["stops"][0]["title"] == "Payment endpoint"
    assert "ghost" not in result["stops"][1]["text"]
    assert result["summary"] == "Payments flow from the route into billing."
    assert result["source"] == "ai+rules"


def test_summary_falls_back_to_the_flow_when_ai_is_unavailable(fake_repo):
    result = ask.ask_tour(RID, "show me how payments work")
    assert result["source"] == "rule-based"
    assert result["summary"].startswith("Code related to “show me how payments work”: payments.py")


def test_slow_ai_does_not_hold_up_the_answer(fake_repo, monkeypatch):
    import time

    monkeypatch.setattr(ask, "AI_ASK_WAIT_SECONDS", 0.2)
    monkeypatch.setattr(ask, "ai_ask_explanations", lambda *a, **k: time.sleep(2) or None)
    started = time.monotonic()
    assert ask.ask_tour(RID, "payments")["source"] == "rule-based"
    assert time.monotonic() - started < 1.5


def test_graph_numbers_the_stops_and_is_cached(fake_repo, monkeypatch):
    calls = []
    monkeypatch.setattr(ask, "ai_ask_explanations", lambda *a, **k: calls.append(1))
    result = ask.ask_tour(RID, "payments")
    ask.ask_tour(RID, "Payments")                                  # same question, different case
    assert len(calls) == 1

    stops = [n for n in result["graph"]["nodes"] if n["tour"] == "stop"]
    assert stops[0]["label"].startswith("1. ") and len(stops) == len(result["stops"])
    ids = {n["id"] for n in result["graph"]["nodes"]}
    assert all(e["from"] in ids and e["to"] in ids for e in result["graph"]["edges"])


def test_endpoint_validates_and_reports_errors(fake_repo, monkeypatch):
    from app.main import app

    client = TestClient(app)
    assert client.post("/api/tour/ask", json={"question": "x"}).status_code == 422
    assert client.post("/api/tour/ask", json={"repo_id": RID, "question": "quantum entanglement"}).status_code == 400
    ok = client.post("/api/tour/ask", json={"repo_id": RID, "question": "show me how payments work"})
    assert ok.status_code == 200 and ok.json()["stops"][0]["path"] == "app/routes/payments.py"


def test_shared_utility_hubs_are_not_pulled_into_a_flow(fake_repo, monkeypatch):
    nodes = GRAPH["nodes"] + [file_node(f"app/other/m{i}.py") for i in range(5)]
    edges = GRAPH["edges"] + [imports(f"app/other/m{i}.py", "app/utils.py") for i in range(5)]
    monkeypatch.setattr("app.dashboard.dependency_graph_service.load_full_graph",
                        lambda _id: {"nodes": nodes, "edges": edges})
    paths = [s["path"] for s in ask.ask_tour(RID, "show me how payments work")["stops"]]
    assert "app/utils.py" not in paths and "app/services/billing.py" in paths


def test_misattached_ai_text_is_rejected_for_a_custom_tour(fake_repo, monkeypatch):
    def fake(stops, question, name, root):
        return {"summary": "", "stops": {1: {"title": "Wrong stop", "text": "The `Invoice` class (`app/models/invoice.py:1`) stores it."}}}
    monkeypatch.setattr(ask, "ai_ask_explanations", fake)
    first = ask.ask_tour(RID, "show me how payments work")["stops"][0]
    assert first["path"] == "app/routes/payments.py" and first["title"] != "Wrong stop"


def test_content_scan_ignores_substrings_and_single_mentions(fake_repo):
    (fake_repo / "app").mkdir(exist_ok=True)
    (fake_repo / "app" / "utils.py").write_text("@login_required\ndef a():\n    pass\n\n@login_required\ndef b():\n    pass\n")
    (fake_repo / "app" / "main.py").write_text("# login is handled elsewhere\n")
    with pytest.raises(tour.TourError, match="could not find code"):
        ask.ask_tour(RID, "login")
