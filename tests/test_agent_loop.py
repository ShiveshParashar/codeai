import copy
import json
from types import SimpleNamespace as NS

import pytest

from app.services import agent_loop, agent_service, agent_tools, repo_profile_service


@pytest.fixture
def tools(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    (root / "src").mkdir(parents=True)
    (root / "node_modules").mkdir()
    (root / "src" / "service.py").write_text(
        "def helper():\n    return 2\n\n\ndef run():\n    return helper() + 1\n"
    )
    (root / "src" / "app.js").write_text("function start() {\n  helper();\n}\n")
    (root / "app").mkdir()
    (root / "app" / "service.py").write_text("x = 1\n")
    (root / "node_modules" / "skip.js").write_text("helper()\n")
    (root / "logo.bin").write_bytes(b"\0\1\2helper")
    (tmp_path / "secret.txt").write_text("outside")

    monkeypatch.setattr("app.services.repository_service.get_repository_path", lambda _id: str(root))
    monkeypatch.setattr(repo_profile_service, "PROFILE_DIR", tmp_path / "profiles")
    return agent_tools.RepoTools("rid")


def test_sandbox_blocks_paths_outside_the_repo(tools):
    assert "not found" in tools.run("read_file", {"path": "../secret.txt"}).lower()
    assert "not found" in tools.run("list_dir", {"path": ".."}).lower()
    assert "not found" in tools.run("grep", {"pattern": "outside", "path": ".."}).lower()
    assert "not found" in tools.run("read_file", {"path": "/etc/passwd"}).lower()


def test_read_file_numbers_lines_and_supports_ranges(tools):
    out = tools.run("read_file", {"path": "src/service.py", "start_line": 5, "end_line": 6})
    assert "lines 5-6 of 6" in out and "    5| def run():" in out and "helper() + 1" in out
    assert tools.sources == [{"file_path": "src/service.py", "symbol_name": None, "start_line": 5, "end_line": 6}]
    assert "only 6 lines" in tools.run("read_file", {"path": "src/service.py", "start_line": 99})


def test_read_file_resolves_unique_names_and_flags_ambiguous_ones(tools):
    assert "src/app.js lines" in tools.run("read_file", {"path": "app.js"})
    ambiguous = tools.run("read_file", {"path": "service.py"})
    assert "Ambiguous" in ambiguous and "src/service.py" in ambiguous and "app/service.py" in ambiguous


def test_grep_skips_ignored_dirs_and_binaries(tools):
    out = tools.run("grep", {"pattern": r"helper\("})
    assert "src/service.py:6" in out and "src/app.js:2" in out
    assert "node_modules" not in out and "logo.bin" not in out
    assert "Invalid regular expression" in tools.run("grep", {"pattern": "("})
    assert tools.run("grep", {"pattern": "zzz-nothing"}).startswith("No matches")


def test_list_dir_and_bad_tool_calls_never_raise(tools):
    listing = tools.run("list_dir", {"path": ""})
    assert "[dir] src" in listing and "node_modules" not in listing
    assert tools.run("nope", {}).startswith("Error: unknown tool")
    assert "bad arguments" in tools.run("read_file", {"wrong": 1})
    assert "not valid JSON" in tools.run("read_file", "{broken")
    assert [s["tool"] for s in tools.steps][:2] == ["list_dir", "read_file"]


# ---------- the loop, with a scripted fake model ----------

def _call(call_id, name, **arguments):
    return NS(id=call_id, function=NS(name=name, arguments=json.dumps(arguments)))


def _reply(content=None, calls=None):
    return NS(choices=[NS(message=NS(content=content, tool_calls=calls))])


class FakeClient:
    def __init__(self, replies):
        self.replies = list(replies)
        self.requests = []
        self.chat = NS(completions=NS(create=self._create))

    def _create(self, **kwargs):
        # Snapshot: the loop mutates its message list after each call.
        self.requests.append({**kwargs, "messages": copy.deepcopy(kwargs["messages"])})
        return self.replies.pop(0)


def test_agent_investigates_then_answers(tools, monkeypatch):
    client = FakeClient([
        _reply(calls=[_call("1", "grep", pattern="def run")]),
        _reply(calls=[_call("2", "read_file", path="src/service.py", start_line=5, end_line=6)]),
        _reply(content="`run` adds one to `helper()`."),
    ])
    monkeypatch.setattr(agent_loop, "_get_client", lambda: client)

    result = agent_loop.run_agent("rid", "what does run do?", "profile text")

    assert result["answer"].startswith("`run` adds one")
    assert [s["tool"] for s in result["steps"]] == ["grep", "read_file"]
    assert {"file_path": "src/service.py", "symbol_name": None, "start_line": 5, "end_line": 6} in result["sources"]

    # Tool results are fed back to the model, and the question is first and last.
    last_messages = client.requests[-1]["messages"]
    assert [m["role"] for m in last_messages if m["role"] == "tool"] == ["tool", "tool"]
    assert any("    5| def run():" in m.get("content", "") for m in last_messages if m["role"] == "tool")
    user_prompt = last_messages[1]["content"]
    assert user_prompt.startswith("Developer question:\nwhat does run do?")
    assert user_prompt.endswith("what does run do?")
    assert client.requests[0]["tools"] and client.requests[0]["tool_choice"] == "auto"


def test_agent_answers_from_a_plain_digest_when_steps_run_out(tools, monkeypatch):
    monkeypatch.setattr(agent_loop, "MAX_STEPS", 2)
    client = FakeClient([
        _reply(calls=[_call("1", "read_file", path="src/service.py")]),
        _reply(calls=[_call("2", "list_dir", path="src")]),
        _reply(content="Final answer from what I gathered."),
    ])
    monkeypatch.setattr(agent_loop, "_get_client", lambda: client)

    result = agent_loop.run_agent("rid", "explain", "ctx")

    assert result["answer"].startswith("Final answer")
    final = client.requests[-1]
    assert "tools" not in final
    # No tool-call messages are replayed (the model cannot try to call a tool);
    # what was gathered travels as plain text instead.
    assert all(m["role"] in {"system", "user"} for m in final["messages"])
    assert "def helper()" in final["messages"][-1]["content"]
    assert "Investigation results" in final["messages"][-1]["content"]


def test_agent_salvages_evidence_when_a_tool_call_fails_midway(tools, monkeypatch):
    class Flaky(FakeClient):
        def _create(self, **kwargs):
            self.requests.append({**kwargs, "messages": copy.deepcopy(kwargs["messages"])})
            reply = self.replies.pop(0)
            if isinstance(reply, Exception):
                raise reply
            return reply

    client = Flaky([
        _reply(calls=[_call("1", "read_file", path="src/service.py")]),
        RuntimeError("tool_use_failed"),
        _reply(content="Answer from the file I read."),
    ])
    monkeypatch.setattr(agent_loop, "_get_client", lambda: client)

    result = agent_loop.run_agent("rid", "explain", "ctx")
    assert result["answer"] == "Answer from the file I read."
    assert "def helper()" in client.requests[-1]["messages"][-1]["content"]


def test_agent_with_no_evidence_raises_so_the_caller_can_fall_back(tools, monkeypatch):
    client = FakeClient([RuntimeError("api down")])
    client._create = lambda **kw: (_ for _ in ()).throw(RuntimeError("api down"))
    client.chat = NS(completions=NS(create=client._create))
    monkeypatch.setattr(agent_loop, "_get_client", lambda: client)
    with pytest.raises(RuntimeError):
        agent_loop.run_agent("rid", "explain", "ctx")


def test_find_symbol_and_call_graph_work_without_an_index(tools):
    found = tools.run("find_symbol", {"name": "run"})
    assert "found by scanning files" in found and "src/service.py lines 5-" in found and "return helper() + 1" in found
    assert "def helper" in tools.run("find_symbol", {"name": "helper"})
    usages = tools.run("call_graph", {"name": "helper"})
    assert "static call graph has nothing" in usages and "src/service.py:6" in usages
    assert "No definition or mention" in tools.run("find_symbol", {"name": "zzz_missing"})


def test_repeated_identical_calls_are_refused(tools):
    first = tools.run("read_file", {"path": "src/service.py"})
    again = tools.run("read_file", {"path": "src/service.py"})
    assert "def helper" in first and "already made this exact call" in again
    assert "lines 2-6 of 6" in tools.run("read_file", {"path": "src/service.py", "start_line": 2})


def test_answer_question_uses_agent_and_falls_back_on_failure(tools, monkeypatch):
    monkeypatch.setattr(agent_service, "build_context", lambda *a, **k: ("ctx", [{"file_path": "a.py", "symbol_name": None, "start_line": 1, "end_line": 2}], "code"))
    monkeypatch.setattr(
        agent_loop, "run_agent",
        lambda *a, **k: {"answer": "agent answer", "steps": [{"tool": "grep", "input": "x"}], "sources": [{"file_path": "b.py", "symbol_name": None, "start_line": 3, "end_line": 4}]},
    )
    out = agent_service.answer_question("rid", "how does it work?")
    assert out["answer"] == "agent answer" and out["steps"][0]["tool"] == "grep"
    assert [s["file_path"] for s in out["sources"]] == ["b.py", "a.py"]

    def boom(*a, **k):
        raise RuntimeError("tool calling unsupported")

    monkeypatch.setattr(agent_loop, "run_agent", boom)
    monkeypatch.setattr("app.services.llm_service.generate_answer", lambda q, c, history=None: "single-shot answer")
    agent_service._answer_cache.clear()
    out = agent_service.answer_question("rid", "how does it work?")
    assert out["answer"] == "single-shot answer" and out["steps"] == []


def test_stats_questions_skip_the_agent(monkeypatch):
    monkeypatch.setattr(agent_service, "build_context", lambda *a, **k: ("profile", [], "stats"))
    monkeypatch.setattr(agent_loop, "run_agent", lambda *a, **k: pytest.fail("agent must not run for stats"))
    monkeypatch.setattr("app.services.llm_service.generate_answer", lambda q, c, history=None: "direct")
    assert agent_service.answer_question("rid", "which languages?")["answer"] == "direct"


class RateLimited(Exception):
    status_code = 429


def test_rate_limits_are_waited_out_and_retried(monkeypatch):
    from app.services import llm_service

    waits = []
    monkeypatch.setattr(llm_service, "_sleep", waits.append)
    attempts = {"n": 0}

    def create(**kwargs):
        attempts["n"] += 1
        if attempts["n"] < 3:
            raise RateLimited("Rate limit reached. Please try again in 2.0s.")
        return "ok"

    client = NS(chat=NS(completions=NS(create=create)))
    assert llm_service.create_with_retry(client, model="m") == "ok"
    assert waits == [2.5, 2.5]


def test_rate_limit_retry_gives_up_on_long_waits_and_other_errors(monkeypatch):
    from app.services import llm_service

    monkeypatch.setattr(llm_service, "_sleep", lambda s: pytest.fail("must not sleep"))

    def too_long(**kw):
        raise RateLimited("try again in 4m10.5s")

    def other(**kw):
        raise ValueError("bad request")

    for create in (too_long, other):
        client = NS(chat=NS(completions=NS(create=create)))
        with pytest.raises(Exception):
            llm_service.create_with_retry(client, model="m")


def test_garbage_final_answers_are_retried_in_prose(tools, monkeypatch):
    client = FakeClient([
        _reply(calls=[_call("1", "read_file", path="src/service.py")]),
        _reply(content='{"path": "src/service.py", "start_line": 1}'),   # model echoes a tool call
        _reply(content='{"path": "x"}'),                                   # digest answer still garbage
        _reply(content="A real prose answer."),                            # strict retry
    ])
    monkeypatch.setattr(agent_loop, "_get_client", lambda: client)
    result = agent_loop.run_agent("rid", "explain", "ctx")
    assert result["answer"] == "A real prose answer."
    assert "reply with plain Markdown text only" in client.requests[-1]["messages"][-1]["content"]
    assert "=== Result of the read file step" in client.requests[-2]["messages"][-1]["content"]
    assert "### read_file(" not in client.requests[-2]["messages"][-1]["content"]


def test_old_tool_results_are_compacted_but_recent_ones_kept():
    big = "src/a.py lines 1-200 of 900\n" + "x = 1\n" * 3000
    messages = [
        {"role": "system", "content": "s"},
        {"role": "user", "content": "q"},
        *[{"role": "tool", "tool_call_id": str(i), "content": big + str(i)} for i in range(4)],
    ]
    agent_loop.compact_messages(messages, budget=4000)
    contents = [m["content"] for m in messages if m["role"] == "tool"]
    assert contents[0].startswith("[earlier result already reviewed") and "src/a.py lines 1-200" in contents[0]
    assert contents[1].startswith("[earlier result")
    # The newest two are only truncated if still needed; they are never dropped.
    assert not contents[2].startswith("[earlier result") and not contents[3].startswith("[earlier result")
    assert contents[3].endswith("3")
    assert agent_loop.estimate_tokens(messages) < agent_loop.estimate_tokens(
        [{"role": "tool", "content": big}] * 4
    )


def test_nothing_is_compacted_when_the_request_already_fits():
    messages = [
        {"role": "user", "content": "q"},
        *[{"role": "tool", "tool_call_id": str(i), "content": "small result"} for i in range(5)],
    ]
    agent_loop.compact_messages(messages, budget=100000)
    assert all(m["content"] in {"q", "small result"} for m in messages)


def test_budgets_follow_the_plans_token_limit(monkeypatch):
    monkeypatch.setattr(agent_loop, "TPM_LIMIT", 8000)
    assert agent_loop.input_token_budget() == int(8000 * 0.85) - agent_loop.MAX_TOKENS
    monkeypatch.setattr(agent_loop, "TPM_LIMIT", 30000)
    assert agent_loop.input_token_budget() > 20000
    monkeypatch.setattr("app.services.llm_service.TPM_LIMIT", 8000)
    assert agent_service._agent_context_budget() == 5000
    monkeypatch.setattr("app.services.llm_service.TPM_LIMIT", 60000)
    assert agent_service._agent_context_budget() == agent_service.CONTEXT_CHAR_BUDGET


def test_every_request_in_a_long_investigation_fits_the_budget(tools, monkeypatch):
    monkeypatch.setattr(agent_loop, "TPM_LIMIT", 8000)
    big_file = tools.root / "src" / "big.py"
    big_file.write_text("\n".join(f"value_{i} = {i}" for i in range(2000)))
    tools.profile["files"] = tools.profile.get("files", []) + ["src/big.py"]

    calls = [_reply(calls=[_call(str(i), "read_file", path="src/big.py", start_line=1 + i * 250, end_line=250 + i * 250)]) for i in range(5)]
    client = FakeClient(calls + [_reply(content="Done.")])
    monkeypatch.setattr(agent_loop, "_get_client", lambda: client)
    monkeypatch.setattr(agent_loop, "MAX_STEPS", 5)

    agent_loop.run_agent("rid", "explain", "ctx " * 500)
    budget = agent_loop.input_token_budget()
    sizes = [agent_loop.estimate_tokens(r["messages"], with_tools="tools" in r) for r in client.requests]
    assert len(sizes) == 6 and max(sizes) <= budget + 400


def test_starting_evidence_is_trimmed_last_and_the_question_survives():
    question = "Why does predict_datapoint scale the inputs?"
    prompt = f"Developer question:\n{question}\n\nInitial evidence:\n" + "evidence line\n" * 4000 + f"\nDeveloper question (repeated):\n{question}"
    messages = [{"role": "system", "content": "s"}, {"role": "user", "content": prompt}]
    agent_loop.compact_messages(messages, budget=3000, prompt_index=1)
    shrunk = messages[1]["content"]
    assert agent_loop.estimate_tokens(messages) <= 3000 + 120
    assert shrunk.startswith("Developer question:\nWhy does predict_datapoint")
    assert shrunk.endswith(question) and "trimmed to fit the token limit" in shrunk


def test_grep_records_one_source_per_file(tools):
    (tools.root / "src" / "many.py").write_text("helper()\nhelper()\nhelper()\n")
    tools.run("grep", {"pattern": r"helper\("})
    paths = [s["file_path"] for s in tools.sources]
    assert len(paths) == len(set(paths))


# ---------- speed: fast path + reasoning effort ----------

def _wire(monkeypatch, intent, context):
    """Stub the context builder and record whether the agent or one-shot ran."""
    ran = []
    monkeypatch.setattr(agent_service, "ensure_profile", lambda _id: {"files": ["src/service.py"]})
    monkeypatch.setattr(agent_service, "classify_question", lambda q, p=None: intent)
    monkeypatch.setattr(agent_service, "build_context", lambda *a, **k: (context, [], intent))
    monkeypatch.setattr(agent_loop, "run_agent", lambda *a, **k: ran.append("agent") or {"answer": "agent", "steps": [], "sources": []})
    monkeypatch.setattr("app.services.llm_service.generate_answer", lambda q, c, history=None: ran.append("one-shot") or "one-shot answer")
    return ran


@pytest.mark.parametrize("intent", ["overview", "setup", "stats"])
def test_overview_setup_and_stats_take_one_model_call(monkeypatch, intent):
    ran = _wire(monkeypatch, intent, "profile + readme")
    out = agent_service.answer_question("rid", "tell me about it")
    assert ran == ["one-shot"] and out["answer"] == "one-shot answer" and out["steps"] == []


def test_whole_file_questions_take_one_model_call(monkeypatch):
    ran = _wire(monkeypatch, "file", "FUNCTIONS...\n\nFULL FILE src/service.py:\ndef run(): ...")
    agent_service.answer_question("rid", "explain src/service.py")
    assert ran == ["one-shot"]


def test_truncated_file_questions_still_use_the_agent(monkeypatch):
    ran = _wire(monkeypatch, "file", "FULL FILE big.py:\n...\n...[file truncated]")
    agent_service.answer_question("rid", "explain big.py")
    assert ran == ["agent"]


@pytest.mark.parametrize("intent", ["code", "functions", "relations"])
def test_open_ended_code_questions_still_investigate(monkeypatch, intent):
    ran = _wire(monkeypatch, intent, "some context")
    agent_service.answer_question("rid", "how does it work?")
    assert ran == ["agent"]


def test_fast_path_can_be_disabled(monkeypatch):
    monkeypatch.setenv("AGENT_FAST_PATH", "0")
    ran = _wire(monkeypatch, "overview", "profile + readme")
    agent_service.answer_question("rid", "tell me about it")
    assert ran == ["agent"]


def test_reasoning_effort_is_low_only_for_reasoning_models(monkeypatch):
    from app.services import llm_service

    monkeypatch.setattr(llm_service, "REASONING_EFFORT", "low")
    assert llm_service.reasoning_kwargs("openai/gpt-oss-120b") == {"reasoning_effort": "low"}
    assert llm_service.reasoning_kwargs("llama-3.3-70b-versatile") == {}
    monkeypatch.setattr(llm_service, "REASONING_EFFORT", "")
    assert llm_service.reasoning_kwargs("openai/gpt-oss-120b") == {}


def test_agent_requests_carry_the_reasoning_setting(tools, monkeypatch):
    monkeypatch.setenv("GROQ_MODEL", "openai/gpt-oss-120b")
    client = FakeClient([_reply(calls=[_call("1", "list_dir", path="")]), _reply(content="done")])
    monkeypatch.setattr(agent_loop, "_get_client", lambda: client)
    agent_loop.run_agent("rid", "q", "ctx")
    assert all(r["reasoning_effort"] == "low" for r in client.requests)


def test_provider_rate_limits_become_a_friendly_429(monkeypatch):
    from fastapi.testclient import TestClient

    from app.main import app

    monkeypatch.setattr("app.api.agent.get_repository_path", lambda _id: "/tmp")

    def limited(*a, **k):
        raise RateLimited("Rate limit reached on tokens per day (TPD). Please try again in 2m17.8s.")

    monkeypatch.setattr(agent_service, "answer_question", limited)
    response = TestClient(app).post("/api/agent/chat", json={
        "repo_id": "12345678-1234-1234-1234-123456789abc", "question": "explain the project",
    })
    assert response.status_code == 429
    detail = response.json()["detail"]
    assert "token limit" in detail and "about 2 minutes" in detail and "Traceback" not in detail
