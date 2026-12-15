import json
import logging
import os
import time
from concurrent.futures import ThreadPoolExecutor

from app.services.agent_tools import TOOLS, RepoTools
from app.services.llm_service import (
    SYSTEM_PROMPT,
    _fit_prompt,
    TPM_LIMIT,
    _get_client,
    _history_messages,
    create_with_retry,
    reasoning_kwargs,
)

logger = logging.getLogger(__name__)

MAX_STEPS = int(os.getenv("AGENT_MAX_STEPS", "8"))
# Reply size is part of what Groq counts against the per-minute allowance.
MAX_TOKENS = int(os.getenv("AGENT_MAX_TOKENS", "2200"))
# After this many seconds the agent stops investigating and writes its answer
# from what it has already read, so no question waits minutes.
TIME_BUDGET_SECONDS = float(os.getenv("AGENT_TIME_BUDGET", "40"))
CHARS_PER_TOKEN = 3.0
KEEP_RECENT_TOOL_RESULTS = 2


def input_token_budget() -> int:
    """Prompt tokens that fit one request: ~85% of the per-minute allowance minus the reply."""
    return max(1500, int(TPM_LIMIT * 0.85) - MAX_TOKENS)


def estimate_tokens(messages: list[dict], with_tools: bool = True) -> int:
    chars = sum(len(json.dumps(m, default=str)) for m in messages)
    if with_tools:
        chars += len(json.dumps(TOOLS))
    return int(chars / CHARS_PER_TOKEN)


def _shrink_middle(text: str, max_chars: int) -> str:
    """Keep the start and end of ``text`` (the question sits at both ends)."""
    if len(text) <= max_chars:
        return text
    head = int(max_chars * 0.6)
    tail = max_chars - head
    return f"{text[:head]}\n...[trimmed to fit the token limit]...\n{text[-tail:]}"


def compact_messages(messages: list[dict], budget: int, prompt_index: int | None = None) -> None:
    """Shrink the request in place until it fits ``budget`` tokens.

    In order: drop old tool results (already reviewed), truncate the rest from
    oldest to newest, and as a last resort trim the middle of the starting
    evidence at ``prompt_index``. The question is never cut.
    """
    def over() -> bool:
        return estimate_tokens(messages) > budget

    tool_indexes = [i for i, m in enumerate(messages) if m["role"] == "tool"]

    # 1. Old results the model has already read.
    for index in tool_indexes[:-KEEP_RECENT_TOOL_RESULTS]:
        if not over():
            return
        content = messages[index]["content"]
        if not content.startswith("[earlier result"):
            head = content.splitlines()[0][:100] if content else ""
            messages[index]["content"] = f"[earlier result already reviewed and dropped to save space: {head}]"

    # 2. Truncate the recent results, oldest first (the newest keeps the most).
    for limit in (1800, 1000):
        for index in tool_indexes[-KEEP_RECENT_TOOL_RESULTS:]:
            if not over():
                return
            messages[index]["content"] = _shrink_middle(messages[index]["content"], limit)

    # 3. Last resort: trim the starting evidence.
    if over() and prompt_index is not None:
        content = messages[prompt_index]["content"]
        excess_chars = int((estimate_tokens(messages) - budget) * CHARS_PER_TOKEN) + 200
        messages[prompt_index]["content"] = _shrink_middle(content, max(1500, len(content) - excess_chars))


TOOL_GUIDANCE = (
    "\n\nYou are an investigating agent with read-only tools for this repository: "
    "list_dir, read_file, grep, find_symbol, call_graph, semantic_search, summarize_path, "
    "file_dependencies, find_files and list_endpoints. "
    "The initial evidence may be incomplete or only loosely related. For any "
    "question about what code does, verify it: open the relevant code with "
    "read_file (use line ranges for long files), find usages with grep, and use "
    "find_symbol / call_graph for definitions and callers. Follow the trail until "
    "you can answer with confidence, then stop calling tools and write the answer. "
    "Cite path:line only from tool output you actually received. If a tool finds "
    "nothing, say so; never invent files, functions or behaviour. Questions that "
    "the REPOSITORY PROFILE already answers (languages, counts, structure) need no tools. "
    "Work efficiently: when the question names a function, class or file, go straight to "
    "find_symbol or read_file instead of browsing folders; use grep to locate the part of a "
    "long file you need (for example form fields or routes) instead of reading from the top; "
    "call several tools at once when they are independent; never repeat a call. "
    "The initial evidence already lists the repository's files: do not call list_dir to "
    "discover them, and do not open a file unless the question needs it. "
    "NEVER fill gaps with what is 'typical' for the framework. Every field name, route, "
    "parameter or value you state must come from code you actually read in this conversation. "
    "If you did not read it, say you did not, and read it first if you still have steps.\n\n"
    "HOW TO ANSWER EACH KIND OF QUESTION:\n"
    "- What does a folder, package or module do: summarize_path on it, then read_file on its "
    "most important file or two; explain its role and how its files fit together.\n"
    "- What does the project do / how is it organised: use the profile, README and entry points; "
    "summarize_path on the main folders; say what you inferred if there is no README.\n"
    "- How does a feature work (login, payments, search): semantic_search and grep for the "
    "feature, then follow the flow file by file with read_file and call_graph, in order.\n"
    "- What does a function or class do: find_symbol, then call_graph for callers and callees.\n"
    "- What depends on / uses a file, or what would break: file_dependencies, then call_graph.\n"
    "- Where is something (config, a route, a constant): grep first, then read_file around the hit.\n"
    "- What endpoints, APIs, routes or commands exist: list_endpoints, then read_file on the handlers.\n"
    "- Find a config, test, migration or any file by name: find_files.\n"
    "- Tests, config, build or deploy: find_files or summarize_path on tests/, or read the manifest and Dockerfile.\n"
    "- Broad questions: cover the main parts in a structured answer, and say which parts you "
    "did not look at instead of guessing."
)


def _assistant_message(message) -> dict:
    """Plain-dict form of an assistant message that made tool calls."""
    return {
        "role": "assistant",
        "content": message.content or "",
        "tool_calls": [
            {
                "id": call.id,
                "type": "function",
                "function": {"name": call.function.name, "arguments": call.function.arguments or "{}"},
            }
            for call in message.tool_calls
        ],
    }


def _answer_from_evidence(client, model, question, initial_context, evidence, history, strict=False) -> str | None:
    """Write the final answer from a plain-text digest of everything gathered.

    No tool-call messages are replayed, so the model cannot try to call a tool
    (Groq rejects tool calls when none are offered).
    """
    digest = _fit_digest("\n\n".join(evidence), limit=_digest_chars(question, initial_context, history))
    prompt = (
        "Developer question:\n"
        f"{question}\n\n"
        "Initial evidence:\n"
        f"{initial_context}\n\n"
        "Investigation results (code you read and searches you ran):\n"
        f"{digest}\n\n"
        "Developer question (repeated):\n"
        f"{question}\n\n"
        "Write the final answer now as Markdown prose for a developer (a short summary, "
        "then sections). Do not output JSON or tool calls. State only what appears in the "
        "evidence above; say clearly what you could not verify and do not guess values."
        + (" Your previous reply was not a readable answer: reply with plain Markdown text only." if strict else "")
    )
    response = create_with_retry(
        client,
        model=model,
        **reasoning_kwargs(model),
        messages=[
            {"role": "system", "content": SYSTEM_PROMPT},
            *_history_messages(history),
            {"role": "user", "content": _fit_prompt(prompt)},
        ],
        temperature=0.2,
        max_tokens=MAX_TOKENS,
    )
    return response.choices[0].message.content


def _evidence_label(call) -> str:
    """Prose heading for a result. Looks nothing like a tool call, so the model
    does not imitate the call format when writing the final answer."""
    try:
        args = json.loads(call.function.arguments or "{}")
    except json.JSONDecodeError:
        args = {}
    detail = ", ".join(f"{k} {v}" for k, v in args.items())
    return f"=== Result of the {call.function.name.replace('_', ' ')} step ({detail}) ==="


def _looks_like_tool_call(text: str | None) -> bool:
    """True when the model answered with JSON/tool-call text instead of prose."""
    if not text:
        return True
    stripped = text.strip()
    if not stripped.startswith(("{", "[")):
        return False
    try:
        return isinstance(json.loads(stripped), (dict, list))
    except json.JSONDecodeError:
        return stripped.startswith("{") and '"' in stripped[:40]


def _digest_chars(question: str, initial_context: str, history) -> int:
    """Characters of investigation results that still fit the token budget."""
    fixed = len(SYSTEM_PROMPT) + len(question) * 2 + len(initial_context) + 700
    fixed += sum(len(str(m.get("content", ""))) for m in _history_messages(history))
    free = int(input_token_budget() * CHARS_PER_TOKEN) - fixed
    return max(3000, min(14000, free))


def _fit_digest(text: str, limit: int = 14000) -> str:
    """Keep the most recent investigation output when the digest is too long."""
    if len(text) <= limit:
        return text
    return "...[earlier results omitted]...\n" + text[-limit:]


def run_agent(
    repository_id: str,
    question: str,
    initial_context: str,
    history: list[dict] | None = None,
) -> dict:
    """Investigate with tools, then answer. Returns answer, steps and sources.

    Raises on any LLM/tool-calling failure so the caller can fall back to a
    single-shot answer.
    """
    tools = RepoTools(repository_id)
    client = _get_client()
    model = os.getenv("GROQ_MODEL", "openai/gpt-oss-120b")

    user_prompt = (
        "Developer question:\n"
        f"{question}\n\n"
        "Initial evidence (may be incomplete):\n"
        f"{initial_context}\n\n"
        "Developer question (repeated):\n"
        f"{question}"
    )
    messages = [
        {"role": "system", "content": SYSTEM_PROMPT + TOOL_GUIDANCE},
        *_history_messages(history),
        {"role": "user", "content": _fit_prompt(user_prompt)},
    ]
    prompt_index = len(messages) - 1

    answer = None
    evidence: list[str] = []

    started = time.monotonic()
    try:
        for _ in range(MAX_STEPS):
            if evidence and time.monotonic() - started > TIME_BUDGET_SECONDS:
                logger.info("Agent time budget reached after %d tool calls", len(evidence))
                break
            compact_messages(messages, input_token_budget(), prompt_index)
            response = create_with_retry(
                client,
                model=model,
                **reasoning_kwargs(model),
                messages=messages,
                tools=TOOLS,
                tool_choice="auto",
                temperature=0.2,
                max_tokens=MAX_TOKENS,
            )
            message = response.choices[0].message

            if not message.tool_calls:
                answer = message.content
                break

            messages.append(_assistant_message(message))
            calls = list(message.tool_calls)
            if len(calls) > 1:
                # Independent calls (grep, search, read) run side by side.
                with ThreadPoolExecutor(max_workers=min(4, len(calls))) as pool:
                    results = list(pool.map(
                        lambda call: tools.run(call.function.name, call.function.arguments), calls,
                    ))
            else:
                results = [tools.run(calls[0].function.name, calls[0].function.arguments)]
            for call, result in zip(calls, results):
                evidence.append(_evidence_label(call) + "\n" + result)
                messages.append({"role": "tool", "tool_call_id": call.id, "content": result})
    except Exception:
        # A malformed tool call or API error mid-investigation: keep what was found.
        if not evidence:
            raise
        logger.exception("Agent loop interrupted after %d tool calls", len(evidence))

    if _looks_like_tool_call(answer):
        answer = _answer_from_evidence(client, model, question, initial_context, evidence, history)
        if _looks_like_tool_call(answer):
            answer = _answer_from_evidence(
                client, model, question, initial_context, evidence, history, strict=True,
            )

    if _looks_like_tool_call(answer):
        raise RuntimeError("Agent returned an empty answer")

    logger.info("Agent used %d tool calls", len(tools.steps))
    return {"answer": answer, "steps": tools.steps, "sources": tools.sources}
